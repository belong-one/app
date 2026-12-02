"""Private badges (SPEC §2, "Badges"): kept in the account store, issued by Verified accounts. OPEN SOURCE.

A private badge is something an organization, group or developer issues and a person holds: it says what they are, and
a listing can ask for it ("holders only", SPEC §5). Everything about a badge lives here, in the same SQLite database as
the accounts (accounts.AccountStore: the folder 0700, the files 0600, deleted rows overwritten, the write-ahead log
emptied after every delete):

  badges         its number (random, 7 digits, never reused: a deleted badge leaves a row with only its number), its
                 name, short description and the organization name its issuer typed (never the issuer's own first
                 name), its version (one more on each edit), its status, its days, and the latest floored holder count
                 (one snapshot a day, no history). Its issuer only as a keyed hash of their account id.
  badge_invites  an invite's random id (the issuer's handle), the issuer's own label for it, its terms (single use, a
                 use limit, an expiry day, switched on or off) and how many times it was used; its code only as a keyed
                 hash (a 10-symbol code could be guessed offline from a plain hash).
  badge_holdings who holds it, only as a keyed hash of the badge number and their account id, so a copy of the database
                 can't join a holding to an account, or one person's badges to each other; the invite they used; its
                 state; the wording they agreed to (version); the day it went live.

Holding changes never take effect when they happen (SPEC §2, "Badges"): accepting, leaving and confirming new wording are
applied every TICK_MINUTES (tick), and an issuer's removals, ends, end dates and edits once a day at DAILY_HOUR UTC
(daily), so neither the public log nor anyone's matches tell when a person accepted or left. Belong revoking a whole
badge applies at once. What reaches the Marketboard is never a badge: only an opaque token per badge (token), made with a
key each session holds alone, on Person.held, put there by the Warden in its own batches (Warden.held_changed).

An issuer gets counts, never people: floored (floor_count) from the daily snapshot. Belong never tells an issuer which
account holds its badge. Store-less sessions (tests, the connector) keep the same tables in memory.

Public badges (SPEC §2, "Badges", "Public badges"): owned by no one, checked by Belong. Anyone asks for one through their
main agent (DemoSession._main_apply_for_badge): the person says what they want a badge for, in their own words, and their
agent chooses the badge's name and the proof it proposes (fixed PROOF_KINDS, and whether it lapses). Every ask first meets
a fixed rule (public_name_problem: Belong's trust words, official wording, contact details, a slur, more than
PUBLIC_NAME_WORDS words, a word with digits or another script's letters passing for its letters; and
public_proof_problem: proof only of the kinds Belong can check now, never answers to questions: UNVERIFIABLE), and asks with the same key
(public_key: case, widths, accents, other scripts' look-alikes and a plural read as one) are one proposal. Interest is
the number of different accounts that asked, each kept only as a keyed hash of the proposal's ref and the account
(asker_key), so a copy of the database can't tell who asked, or join one person's asks. Saying something personal
or sensitive about the person is never a reason to refuse a name: applying is their own choice to share it, and a public
badge they hold shows only where they choose (today only on their own profile while turned on, and on their own application card). A person has at most
PUBLIC_BADGES_MAX public badges at once, counting every one of theirs not over (waiting to open, waiting for proof, being
checked, held and turned on; one held and turned off doesn't count); at the most, a new one isn't made ("full") until they
withdraw, turn off or leave one themselves (never one removed for them), and asking for one they already have answers as
before.

Shown or off (SPEC §2, "Public badges"): every held public badge has its own active flag (public_badge_apps.active).
Turned off, it is still held (no applying again) and still lapses by its own rules, but it isn't on their profile, isn't
shown, and isn't used for anything; turned on, it is as before. At most ACTIVE_MAX are on at once: turning on one more is
refused in fixed words (ACTIVE_FULL). A holding's flag is settled by code on its holder's next read (_settle_active): a
new grant, or a holding kept from before the flag, is on while fewer than ACTIVE_MAX of theirs are, oldest grant first,
else off (the store keeps holdings only under keyed hashes, so nothing can group one person's holdings without their
account). Only the person's own tap on its card, or their own agent through the same method, turns one on or off. Once interest reaches the admin panel's number
(plans.NUMBERS "public_badge_interest") the proposal waits for Belong's review (badge_review.py, or Belong staff in the
admin panel without one), which may keep the proposed proof, correct it or refuse; approved, the fixed rule runs again
and the badge is made with its proof written down once for everyone, as fixed kinds (PROOF_KINDS) and whether it lapses,
never anyone's free text. Nobody but Belong's review makes a badge: an agent's choice is only a proposal.

Applying (SPEC §2, "Public badges"): what a person asks for is a badge to hold, so their ask is their application. For a
badge Belong has made, it starts at once; for one not made yet, it waits, and when Belong makes the badge every account
that asked gets an application started (public_decide, under the same keyed hash as its ask), never a holding. An
application waits for its own proof (APP_START), which the person sends through the chat card: a photo (proof_problem:
an image of PROOF_TYPES, at most PROOF_MAX_BYTES) and/or a short line of text (a register or license number; never an
email address), or for a badge proven by a code on a public profile (PROFILE_CODE) the https link to their profile on
one of the sites its setup names (link_problem): Belong opens that page (proof_fetch.py) and the check runs only when
their own one-time code (profile_code: a keyed hash of a random salt kept on their application, never the code itself)
is in its text, a match made by code, never by the AI (code_on_page). Which kinds prove a badge, and whether all of them
are needed together or any one is enough (together), is Belong's review's choice for that badge, case by case, never a
rule keyed on its severity: an application of a badge proven by its kinds together sends every one of them before it is
checked (_covers), and the check judges them as one proof. The proof is held in memory only (BadgeBook._proofs), never in the store, until Belong's proof-check AI
(proof_check.py) decides, and never PROOF_HOLD_HOURS or more (public_expire_proofs), at most PROOFS_HELD_MAX at once; a
new book on a store sends applications left being checked back to waiting for proof (_proofs_lost); nobody else decides an application, Belong staff included. When the
ID check gave the applicant's identity document a country (an ISO code, read from the ID check at the moment of the
check, never held with the proof), the check first asks whether the badge is allowed there, and a strict "not allowed" closes that person's application alone
(COUNTRY_REFUSAL) before their proof is sent anywhere; a country never makes a badge pass. A strict approve makes them hold the
badge (until a year at most, or the proof's own day, when the badge lapses); a refusal for a RESEND code sends it back to
waiting for proof with that code, until RESEND_MOST of them, and any other refusal closes it with a fixed reason
(APP_CLOSED); anything else is tried again, CHECK_TRIES times, then closes. Every made badge says what to send before
anything is sent (send_words: a line written once for everyone by Belong's proof-check AI and let through by the Warden,
or fixed words from its kinds). Every public badge is verified: answers to a few questions (QUESTIONS) are no proof
kind any more (RETIRED_KINDS: never proposed, approved, set up or applied with), so a name whose only proof would be
answers is refused (UNVERIFIABLE), and a made badge whose proof let answers pass is closed when a book opens on its store
(_unverified_removed). The proof is dropped at the decision. A person
sees only their own applications, in four states (waiting for the badge, send proof, being checked, held), never a
count, and can leave a badge or withdraw an application at any time, one still waiting for its badge included (their
ask then no longer counts: public_leave). One that is over (Belong refused the badge, or the application closed for any
reason) is deleted from their view at once, their own agent saying why once (public_closures_of, public_outcome); the
store keeps of it only what a fixed rule needs (_app_closed), never shown. A proposal still waiting after
PUBLIC_WAITING_DAYS closes for its askers ("not_opened"). Public badges held and turned on show only on their own profile and
application cards for now: holders-only listings take private badges alone, so no public badge reaches the board, a
match, an introduction or the Matchmaker.

  public_badges       its random ref, its name (the first ask's wording, tidied: public_display) and key, its state
                      (waiting, reviewing, made, refused, removed), its days, who reviewed it ("agent", "staff" or
                      "rules"), a refusal's code (REFUSALS), the proof kinds and expiry rule its first ask proposed
                      (asked_proof, asked_lapses), Belong's own once made (proof, lapses, and whether its kinds are
                      needed together: together) with its severity (SEVERITIES)
                      and the review rules' version they were decided under (rules), its number once made, when a review
                      last failed, a RECHECKS code while it waits to go back to review and the version that last sent it
                      back (recheck, rechecked), and its setup once made: what to send (guide; questions, a JSON list
                      kept only from when answers were a proof kind, always NULL now), what it means and the checklist of what its proof must
                      show (about, checklist as a JSON list), where it comes from in the main countries that grant
                      it (where_list, a JSON list of {country, proof}), for a badge proven by a code on a public
                      profile the sites where such a profile shows it (sites, a JSON list of bare domain names: SITES_MAX
                      at most, each by site_problem's fixed shape), its state, tries and setup rules' version (setup,
                      setup_tries, setup_failed_at, setup_rules), and a proposal too broad to check one way keeps the
                      narrower names its review offered (narrower, a JSON list). A refusal keeps the review rules'
                      version it was decided under too (rules), so one judged under older rules is retired.
  public_badge_asks   the ref, the asker's keyed hash, the name and proof their agent asked with, and the day.
  public_badge_apps   the ref, the applicant's keyed hash (their ask's), the state (proof, checking, held, closed: a
                      closed one only while a fixed rule needs it, with nothing but its code, its days, wrong and
                      misfit), a closure's code, its days, failed checks, who decided ("agent"), the day a held badge runs out,
                      why its last proof was sent back and how many were (again, wrong), for answers sent back which
                      fell short (short: SHORT_CODES), and whether a proof of theirs was sent back as not fitting the
                      badge since its proof was last decided (misfit), which checklist items its last proof
                      didn't show (missing: item numbers only), how a held one was proven (proven_kinds,
                      proven_severity, proven_together), a random salt its one-time profile code is made from
                      (code_salt: the code itself is never kept, and is useless without Belong's key), and whether a
                      held one is turned on (active: 1 shown on their profile, 0 off, NULL not settled yet).

There is no count of how often a person sends proof: each application has its own tries (RESEND_MOST), and at most
PROOFS_HELD_MAX proofs are held at once. Belong's own AI calls (reviews, setups, place research, proof checks) have no
Belong-wide daily cap: each badge, place and application has its own tries and backoff.

Standard library only (and accounts.py, schema.py).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from .accounts import AccountStore
from .banned import base as banned_base
from .banned import problems as banned_problems
from .banned import folded  # the look-alike reading the trust words use (kept under this name for badges)
from .places import countries as world_countries, country as world_country
from .schema import contact_problems, text_problems, vouching_problems

BANNED_WORDING = "that wording isn't allowed"  # a slur or hate number in a badge's text, never which

NAME_MAX = 40
DESCRIPTION_MAX = 200
ISSUER_NAME_MAX = 60
LABEL_MAX = 40
BADGES_PER_ISSUER = 100
INVITES_PER_BADGE = 200
EDITS_PER_MONTH = 3
TICK_MINUTES = 15
DAILY_HOUR = 4  # UTC: the daily update (issuer actions), then the count snapshot
NOTICE_DAYS = 30  # how long a holder's notice of a badge no longer held is kept for them
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O or U
CODE_LENGTH = 10  # 50 bits
NUMBER_DIGITS = 7
STATUSES = ("live", "ended", "revoked", "seeded", "deleted")
STATES = ("pending", "live", "paused", "leaving", "removing")
TOKEN = re.compile(r"b[0-9a-f]{16}")
ATTEMPTS_PER_HOUR = 10  # failed codes per account in an hour
ATTEMPTS_PER_ADDRESS = 30  # failed codes per connection address in an hour


def token(key: bytes, number: int) -> str:
    """The board token of a badge for one session: opaque, the same for every holder, nothing of the badge in it."""
    return "b" + hmac.new(key, f"badge|{int(number)}".encode(), hashlib.sha256).hexdigest()[:16]


def floor_count(n: int) -> str:
    """A holder or use count as an issuer sees it: "Fewer than 5", then down to a multiple of 5 below 100, of 10 below
    1000, of 100 above. So a count never moves by one person."""
    n = max(0, int(n))
    if n < 5:
        return "Fewer than 5"
    step = 5 if n < 100 else 10 if n < 1000 else 100
    return f"{n - n % step}+"


# The words that would make a badge look like Belong, the Warden or the ID check speaks for it, each read as a whole word
# after folding (folded): look-alike letters and digits, marks and widths read as the letters they stand for. The
# longer ones are also refused anywhere inside the text with spaces and punctuation taken out ("Bel ong team").
TRUST_WORDS = ("belong", "warden", "verified", "official", "identity", "kyc", "id")
_INSIDE_MIN = 6
_FOLDED_WORDS = {folded(w): w for w in TRUST_WORDS}


def badge_text_problems(text, limit: int, check_words: bool = True) -> list:
    """What an issuer writes (a badge's name, description, issuer name, an invite's label): plain short text with no
    contact details (schema.text_problems), no claim the ID check vouches for it (schema.vouching_problems), and none of
    the trust words however they are spelled. No person-name rule: a badge may carry a real company's name. check_words: also
    no slur or hate number (banned.problems, "badge": what others are shown; an invite's label is the issuer's own and
    isn't checked), said only as BANNED_WORDING, never repeating the text."""
    out = text_problems(text, limit)
    if out:
        return out
    if check_words and banned_problems(text, "badge"):
        out.append(BANNED_WORDING)
    out += vouching_problems(text)
    f = folded(text)
    words = set(re.findall(r"\w+", f))
    joined = "".join(re.findall(r"\w+", f))
    bad = [w for fw, w in _FOLDED_WORDS.items() if fw in words or (len(fw) >= _INSIDE_MIN and fw in joined)]
    if bad:
        out.append(f"{text!r} would look like Belong or the Warden speaks for it")
    return out


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(text):
    """A typed or linked invite code in its one form (10 symbols of CODE_ALPHABET), or None: case, spaces and hyphens
    don't matter, and I, L and O read as 1, 1 and 0."""
    if not isinstance(text, str) or len(text) > 40:
        return None
    t = re.sub(r"[\s-]", "", text).upper().translate(str.maketrans({"I": "1", "L": "1", "O": "0"}))
    return t if len(t) == CODE_LENGTH and all(c in CODE_ALPHABET for c in t) else None


def shown_code(code: str) -> str:
    return f"{code[:5]}-{code[5:]}"


def code_hash(key: bytes, code: str) -> str:
    return hmac.new(key, f"invite|{code}".encode(), hashlib.sha256).hexdigest()


def seeded_holder(seed_key: bytes, person_id: str, share: int) -> bool:
    """Does a simulated person hold the demo's seeded badge: a keyed draw, one in `share`, that takes nothing from the
    simulation's own random numbers."""
    return int(hmac.new(seed_key, f"held|{person_id}".encode(), hashlib.sha256).hexdigest()[:8], 16) % share == 0


# The demo's seeded badge (SPEC §2, "Badges"): one per database, with no issuer account, held by about one simulated
# person in SEEDED_SHARE (from SEEDED_SINCE_DAYS before the board starts, so they are settled holders) so the presenter
# can show a holders-only listing matching. Its board token is made with a key derived from the simulation's seed, so
# the simulated people's records, and runs, come out the same whatever number the badge was given.
SEEDED_SHARE = 8
SEEDED_SINCE_DAYS = 30


def seed_key(seed) -> bytes:
    """The key the demo's seeded badge's board token and its simulated holders are drawn with, from the seed alone."""
    return hashlib.sha256(f"demo-badge|{seed}".encode()).digest()


def seeded_token(key: bytes) -> str:
    """The seeded badge's board token: opaque, the same shape as any badge's (token)."""
    return "b" + hmac.new(key, b"badge|seeded", hashlib.sha256).hexdigest()[:16]


def seeded_held(key: bytes, person_id: str, today: str) -> tuple:
    """Person.held for a simulated person: the seeded badge, from SEEDED_SINCE_DAYS before today, if the keyed draw
    (seeded_holder) gives it to them; else nothing."""
    if not seeded_holder(key, person_id, SEEDED_SHARE):
        return ()
    since = (datetime.fromisoformat(str(today)[:10]) - timedelta(days=SEEDED_SINCE_DAYS)).date().isoformat()
    return ((seeded_token(key), since),)


class Attempts:
    """Failed invite codes, in memory only (never stored): at most ATTEMPTS_PER_HOUR per account and
    ATTEMPTS_PER_ADDRESS per connection address in an hour; past either, a code isn't even looked up."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failed: dict = {}

    def _recent(self, key) -> list:
        now = self._clock()
        kept = [t for t in self._failed.get(key, []) if now - t < 3600]
        self._failed[key] = kept
        return kept

    def allow(self, account, address=None) -> bool:
        return len(self._recent(("a", account))) < ATTEMPTS_PER_HOUR and \
            (address is None or len(self._recent(("c", address))) < ATTEMPTS_PER_ADDRESS)

    def failed(self, account, address=None) -> None:
        for key in (("a", account),) + ((("c", address),) if address is not None else ()):
            self._recent(key).append(self._clock())


def invite_open(i: dict, today: str) -> bool:
    """An invite's terms, for one that matched a code: switched on, its badge live (or the demo's seeded one) with no end
    day reached, not expired, its uses under its limit."""
    return bool(i["enabled"]) and i["b_status"] in ("live", "seeded") and not (i["b_ends"] and i["b_ends"] <= today) \
        and not (i["expires_on"] and i["expires_on"] <= today) \
        and (i["use_limit"] is None or i["uses"] < i["use_limit"])


def issued_by(badge_issuer, account_issuer_key: str) -> bool:
    """Is this account the badge's issuer (keyed hashes compared): then it can't hold it."""
    return badge_issuer is not None and hmac.compare_digest(badge_issuer, account_issuer_key)


class BadgeError(ValueError):
    """A badge action refused, in words for the person."""


NO_SUCH_BADGE = "No such badge."
CODE_FAILS = "That code doesn't work."


def _day(now) -> str:
    return str(now)[:10]


def _now() -> str:
    """Now in UTC, in the shape the demo's real clock gives (for a caller that passes no time of its own)."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat() + "Z"


def _day_before(day: str, days: int) -> str:
    return (datetime.fromisoformat(day) - timedelta(days=days)).date().isoformat()


class BadgeBook:
    """The badges, invites and holdings of one account store (or of a store in memory, without one). Accounts are named
    by their id as the caller holds it (an account id, or "s|" + a person id without a store); only keyed hashes of it
    are written. Lock order: the session's lock, then the store's, never the reverse."""

    def __init__(self, store: AccountStore = None, key: bytes = None):
        self._store, self._own = store, store is None  # without a store, one in memory, made when first needed
        self._key = key if isinstance(key, bytes) and len(key) >= 32 else secrets.token_bytes(32)
        self.attempts = Attempts()
        # Proof sent for a public badge application (photo bytes, its type, an identity document's photo and its type,
        # text, the link to their public profile and whether their code was found on it), in memory only, never in the
        # store: {(ref, app_key): {"id", "photo", "mime", "id_photo", "id_mime", "text", "answers", "link", "code_seen",
        # "at"}}, dropped at the decision (public_check_decide), or once held PROOF_HOLD_HOURS (public_expire_proofs).
        self._proofs = {}
        # Why an application of theirs closed, in memory only, for its applicant's own agent to say once in their chat
        # (DemoSession._badge_progress through public_closures_of): {(ref, app_key): {"name", "why", "choices", "at"}},
        # taken when said, dropped after CLOSED_NOTE_HOURS, at most CLOSED_NOTES_MAX. The closed application itself is
        # deleted at once (_app_closed), so this is the only trace of it a person's own view is told by.
        self._closed = {}
        if store is not None:
            self._proofs_lost()
            self._unverified_removed()
            self._refusals_retired()
            self._closed_trimmed()
            self._setups_renewed()

    def _proofs_lost(self) -> None:
        """A new book on a store: no proof is held yet (they live in memory only), so an application the store still
        says is being checked lost its proof when the server restarted or the demo was reset: it waits for proof
        again."""
        try:
            self._tx(lambda db: db.execute("UPDATE public_badge_apps SET state='proof', tries=0, failed_at=NULL WHERE "
                                           "state='checking'"))
        except Exception:
            pass

    def _unverified_removed(self, now=None) -> int:
        """A new book on a store: every public badge is verified, so nothing stays proven by a retired kind (RETIRED_KINDS:
        answers to questions). A made badge whose proof holds one (alone, or as one of "any one of these") is taken away
        the way Belong removes a badge (state removed, its name refused with UNVERIFIABLE until Belong clears it), its
        setup and place research dropped, and every application of it closes with UNVERIFIABLE (_app_closed: gone from
        its applicant's view at once, their own agent saying why once). A holding of any other badge that was proven by a
        retired kind (proven_kinds, recorded when it was granted) closes the same way, the badge itself staying as it
        is. Any proof held for them is dropped. Runs by itself, by code, never a hand edit: how many applications
        closed."""
        day = _day(now) if now else datetime.utcnow().date().isoformat()
        retired = lambda text: any(k in RETIRED_KINDS for k in str(text or "").split(","))

        def run(db):
            closed, refs = 0, []
            for r in db.execute("SELECT ref, proof FROM public_badges WHERE state='made'").fetchall():
                if not retired(r["proof"]):
                    continue
                refs.append(r["ref"])
                db.execute("UPDATE public_badges SET state='removed', why=?, recheck=NULL, setup=NULL, guide=NULL, "
                           "questions=NULL, about=NULL, checklist=NULL, where_list=NULL, sites=NULL, by_place=NULL "
                           "WHERE ref=?", (UNVERIFIABLE, r["ref"]))
                db.execute("DELETE FROM public_badge_places WHERE ref=?", (r["ref"],))
                for (key,) in db.execute("SELECT app_key FROM public_badge_apps WHERE ref=? AND state!='closed'",
                                         (r["ref"],)).fetchall():
                    closed += self._app_closed(db, r["ref"], key, UNVERIFIABLE, day)
            for a in db.execute("SELECT ref, app_key, proven_kinds FROM public_badge_apps WHERE state='held'").fetchall():
                if retired(a["proven_kinds"]):
                    refs.append(a["ref"])
                    closed += self._app_closed(db, a["ref"], a["app_key"], UNVERIFIABLE, day)
            return closed, refs
        try:
            closed, refs = self._tx(run, delete=True)
        except Exception:
            return 0
        for ref in set(refs):
            self._drop_proofs(ref)
        return closed

    def _setups_renewed(self) -> None:
        """A new book on a store: every made badge set up, or left with fixed words, under older setup rules than
        SETUP_RULES is set up again, once, by itself (public_setups_pending picks it up; what it says now stays on its
        card meanwhile, and a redo that gives nothing keeps it). Marked with this version at once, so it is never redone
        again under it. One still being set up under the older rules (its tries part used) gets all SETUP_TRIES again
        under these."""
        try:
            self._tx(lambda db: db.execute(
                "UPDATE public_badges SET setup=NULL, setup_tries=0, setup_failed_at=NULL, setup_rules=? WHERE "
                "state='made' AND COALESCE(setup_rules, 1) < ?", (SETUP_RULES, SETUP_RULES)))
        except Exception:
            pass

    def _refusals_retired(self) -> None:
        """A new book on a store: a proposal refused for a reason Belong no longer refuses for (one not in REFUSALS) is
        deleted with its asks (overwritten), so its name reads afresh when asked again and no card says a reason that is
        no longer one."""
        codes = tuple(REFUSALS)
        marks = ",".join("?" * len(codes))
        try:
            self._tx(lambda db: [db.execute(f"DELETE FROM public_badge_asks WHERE ref IN (SELECT ref FROM public_badges "
                                            f"WHERE state='refused' AND why NOT IN ({marks}))", codes),
                                 db.execute(f"DELETE FROM public_badges WHERE state='refused' AND why NOT IN ({marks})",
                                            codes)], delete=True)
        except Exception:
            pass

    def _closed_trimmed(self) -> None:
        """A new book on a store: a closed application keeps only what a fixed rule needs (_app_closed): one no rule
        needs is deleted, with its ask, and the rest keep only their keyed hashes, why they closed, how many proofs were
        sent back and whether one didn't fit the badge; the asks of a proposal closed because too few asked in time go
        too. So closed applications from before this rule, and their asks, are trimmed by themselves."""
        marks = ",".join("?" * len(APP_FINAL))
        try:
            self._tx(lambda db: [
                db.execute(f"DELETE FROM public_badge_apps WHERE state='closed' AND COALESCE(why, '') NOT IN ({marks}) "
                           "AND ((wrong=0 AND misfit=0) OR COALESCE(why, '') IN ('removed', 'unverifiable'))", APP_FINAL),
                db.execute("UPDATE public_badge_apps SET tries=0, failed_at=NULL, until=NULL, again=NULL, again_part=NULL, short=NULL, "
                           "missing=NULL, proven_kinds=NULL, proven_severity=NULL, proven_together=0, code_salt=NULL "
                           "WHERE state='closed'"),
                db.execute("DELETE FROM public_badge_asks WHERE ref IN (SELECT ref FROM public_badges WHERE state IN "
                           "('made', 'removed')) AND NOT EXISTS (SELECT 1 FROM public_badge_apps a WHERE "
                           "a.ref=public_badge_asks.ref AND a.app_key=public_badge_asks.asker_key AND a.state IN "
                           "('proof', 'checking', 'held'))"),
                db.execute("DELETE FROM public_badge_asks WHERE ref IN (SELECT ref FROM public_badges WHERE "
                           "state='refused' AND why='not_opened')")], delete=True)
        except Exception:
            pass

    def public_refusals_retired(self, version: int) -> int:
        """Past judgments under older rules don't stand: every proposal Belong's review agent refused by its own
        judgment (reviewed_by "agent", for a JUDGED code) under older review rules than version (badge_review
        .RULES_VERSION; one stored before refusals recorded a version counts as older) is deleted with its asks
        (overwritten), so asking for its name again is reviewed afresh under the rules now. A refusal by the fixed
        rule (RULE_CODES, or reviewed by "rules"), by Belong staff, or by the agent under these rules stands. The caller
        passes the version (DemoSession, at its start and wherever re-reviews are scheduled): this module never imports
        the review. How many were retired."""
        codes = JUDGED
        marks = ",".join("?" * len(codes))
        where = (f"state='refused' AND reviewed_by='agent' AND why IN ({marks}) AND (rules IS NULL OR rules<?)")
        args = (*codes, int(version))
        try:
            refs = [r["ref"] for r in self._rows(f"SELECT ref FROM public_badges WHERE {where}", args)]
        except Exception:
            return 0
        if not refs:
            return 0
        self._tx(lambda db: [db.execute(f"DELETE FROM public_badge_asks WHERE ref IN (SELECT ref FROM public_badges "
                                        f"WHERE {where})", args),
                             db.execute(f"DELETE FROM public_badges WHERE {where}", args)], delete=True)
        for k in [k for k in self._closed if k[0] in refs]:
            self._closed.pop(k, None)
        return len(refs)

    # -- closed applications: deleted from view at once (SPEC §2, "Public badges") ------------------------------------

    def _closed_expired(self) -> None:
        """Every note of why an application closed that is older than CLOSED_NOTE_HOURS goes: called by each reader and
        writer of the notes, so none is ever said, or kept, past its hours."""
        now = time.monotonic()
        for k in [k for k, v in self._closed.items() if now - v["at"] > CLOSED_NOTE_HOURS * 3600]:
            self._closed.pop(k, None)

    def _note_closed(self, ref, key, name, why, choices=None) -> None:
        """Keep, in memory only, why one application closed, for its applicant's own agent to say once."""
        now = time.monotonic()
        self._closed_expired()
        self._closed.pop((ref, key), None)
        self._closed[(ref, key)] = {"name": str(name or ""), "why": why, "choices": list(choices) if choices else None,
                                    "at": now}
        while len(self._closed) > CLOSED_NOTES_MAX:
            self._closed.pop(next(iter(self._closed)))

    def _app_closed(self, db, ref, key, why, day, by=None) -> bool:
        """Inside a transaction: one application closes. It goes from its applicant's view at once, and from the store
        too unless a fixed rule needs it: a closure that stands until its retention (APP_FINAL), how many proofs were
        sent back (wrong, carried over to a new application) and whether a proof of theirs didn't fit the badge
        (misfit, counted for MISFIT_APPLICANTS). Kept, it keeps only those, its keyed hashes and its days, never shown,
        until its retention (APP_KEPT_DAYS); its ask goes either way. Why it closed is noted in memory for its applicant's
        own agent to say once (_note_closed). by: who decided ("agent"), or None to leave it as it is. Whether it was
        open."""
        row = db.execute("SELECT a.state, a.wrong, a.misfit, b.name FROM public_badge_apps a JOIN public_badges b "
                         "USING(ref) WHERE a.ref=? AND a.app_key=?", (ref, key)).fetchone()
        if row is None or row["state"] == "closed":
            return False
        # A badge Belong removed takes no new application (until staff clear it, which deletes its rows), so how many
        # proofs were sent back and whether one didn't fit serve no rule there; nor for a holding closed because what
        # proved it is no proof any more (UNVERIFIABLE).
        if why in APP_FINAL or (why not in APP_REMOVED and (int(row["wrong"] or 0) > 0 or int(row["misfit"] or 0) == 1)):
            db.execute("UPDATE public_badge_apps SET state='closed', why=?, decided_on=?, decided_by=COALESCE(?, "
                       "decided_by), tries=0, failed_at=NULL, until=NULL, again=NULL, again_part=NULL, short=NULL, missing=NULL, "
                       "proven_kinds=NULL, proven_severity=NULL, proven_together=0, code_salt=NULL, active=NULL WHERE ref=? AND "
                       "app_key=?", (why, day, by, ref, key))
        else:
            db.execute("DELETE FROM public_badge_apps WHERE ref=? AND app_key=?", (ref, key))
        db.execute("DELETE FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, key))
        self._note_closed(ref, key, row["name"], why)
        return True

    def public_closures_of(self, account: str, skip=()) -> list:
        """Why this account's own applications closed since its agent last said, taken from memory as they are read
        (each said once): [{ref, name, why, choices}], why an APP_CLOSED or REFUSALS code and choices the narrower names
        of a name too broad (or None). For its own agent's line alone (DemoSession._badge_progress), never a card. skip:
        refs whose notes stay for now (a reply to their ask is answering about them: public_closure_said)."""
        out = []
        self._closed_expired()
        for k in list(self._closed):
            if k[0] not in skip and hmac.compare_digest(self.asker_key(k[0], account), str(k[1])):
                v = self._closed.pop(k)
                out.append({"ref": k[0], "name": v["name"], "why": v["why"], "choices": v["choices"]})
        return out

    def public_closure_said(self, account: str, ref) -> None:
        """The reply to their own ask already said why this one is over (DemoSession._main_apply_for_badge): its note
        goes, so it is never said a second time."""
        if ref is not None:
            self._closed.pop((ref, self.asker_key(ref, account)), None)
        self._closed_expired()

    def public_outcome(self, account: str, ref):
        """Why one of this account's own asks or applications is over, for the reply that says so: {"why", "choices"}
        (a REFUSALS or APP_CLOSED code, and for a name too broad the narrower names Belong's review offered), or None
        when nothing of theirs is kept for it. Read from what a fixed rule keeps (a refused proposal and their ask, a
        badge Belong removed, a closed application kept for its rule); never shown as a card."""
        b = self.public_row(ref)
        if b is None:
            return None
        key = self.asker_key(ref, account)
        if b["state"] == "removed":
            return {"why": UNVERIFIABLE if b["why"] == UNVERIFIABLE else "removed", "choices": None}
        if b["state"] == "refused":
            if not self._rows("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, key)):
                return None
            why = b["why"] if b["why"] in REFUSALS else "unchecked"
            return {"why": why, "choices": stored_names(b["narrower"]) if why == TOO_BROAD else None}
        if b["state"] == "made":
            app = self._rows("SELECT why FROM public_badge_apps WHERE ref=? AND app_key=? AND state='closed'", (ref, key))
            if app:
                return {"why": app[0]["why"] if app[0]["why"] in APP_CLOSED else "unchecked_proof", "choices": None}
        return None

    @property
    def store(self) -> AccountStore:
        if self._store is None:
            self._store = AccountStore(":memory:")
        return self._store

    def close(self) -> None:
        """Close the store in memory this book made for itself (never a store it was given)."""
        if self._own and self._store is not None:
            self._store.close()
            self._store = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # -- keyed hashes ------------------------------------------------------------------------------------------------

    def _h(self, *parts) -> str:
        return hmac.new(self._key, "|".join(str(p) for p in parts).encode(), hashlib.sha256).hexdigest()

    def issuer_key(self, account: str) -> str:
        return self._h("issuer", account)

    def holder_key(self, number: int, account: str) -> str:
        return self._h("holder", int(number), account)

    # -- the store ---------------------------------------------------------------------------------------------------

    def _rows(self, sql: str, args=()) -> list:
        with self.store._lock:
            return [dict(r) for r in self.store._db.execute(sql, args)]

    def _tx(self, fn, delete: bool = False):
        """fn(db) inside one write transaction on the store's lock; the write-ahead log emptied after a delete."""
        with self.store._lock:
            db = self.store._db
            db.execute("BEGIN IMMEDIATE")
            try:
                out = fn(db)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
            if delete:
                self.store._checkpoint()
            else:
                self.store._private()
            return out

    def _badge(self, number):
        if not isinstance(number, int) or isinstance(number, bool):
            return None
        rows = self._rows("SELECT * FROM badges WHERE number=?", (number,))
        return rows[0] if rows else None

    def _owned(self, issuer: str, number, now=None) -> dict:
        """The issuer's own badge, or BadgeError "No such badge." (another's and a missing one read the same). With now:
        an action that needs it live, its end day not come."""
        b = self._badge(number)
        if b is None or b["issuer_key"] is None or not hmac.compare_digest(b["issuer_key"], self.issuer_key(issuer)):
            raise BadgeError(NO_SUCH_BADGE)
        if now is not None and (b["status"] != "live" or (b["ends_on"] and b["ends_on"] <= _day(now))):
            raise BadgeError("That badge has ended.")
        return b

    def _texts(self, name, description, issuer_name) -> None:
        for text, limit, what in ((name, NAME_MAX, "name"), (description, DESCRIPTION_MAX, "description"),
                                  (issuer_name, ISSUER_NAME_MAX, "issuer name")):
            problems = badge_text_problems(text, limit)
            if problems:
                raise BadgeError(f"The badge's {what} can't be used: {problems[0]}.")

    @staticmethod
    def _end_day(ends_on, now):
        if ends_on in (None, ""):
            return None
        try:
            day = datetime.fromisoformat(str(ends_on)).date().isoformat()
        except ValueError:
            raise BadgeError("An end date is a day, like 2027-06-30.")
        if day <= _day(now):
            raise BadgeError("An end date is a day after today.")
        return day

    # -- the issuer's badges ------------------------------------------------------------------------------------------

    def create(self, issuer: str, name, description, issuer_name, now, ends_on=None) -> int:
        """A new live badge of this issuer's: its number."""
        self._texts(name, description, issuer_name)
        end = self._end_day(ends_on, now)
        ik = self.issuer_key(issuer)

        def make(db):
            if db.execute("SELECT COUNT(*) FROM badges WHERE issuer_key=?", (ik,)).fetchone()[0] >= BADGES_PER_ISSUER:
                raise BadgeError(f"At most {BADGES_PER_ISSUER} badges per issuer.")
            while True:
                number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                if db.execute("SELECT 1 FROM badges WHERE number=?", (number,)).fetchone() is None:
                    break
            db.execute("INSERT INTO badges(number, issuer_key, name, description, issuer_name, version, status, "
                       "created_on, ends_on) VALUES (?, ?, ?, ?, ?, 1, 'live', ?, ?)",
                       (number, ik, name, description, issuer_name, _day(now), end))
            return number
        return self._tx(make)

    def edit(self, issuer: str, number, now, name=None, description=None, issuer_name=None) -> None:
        """New wording (any of the three): a new version at once, at most EDITS_PER_MONTH a month; every holding of the
        old wording pauses at the next daily update until its holder confirms the new one (confirm)."""
        b = self._owned(issuer, number, now)
        new = (b["name"] if name is None else name, b["description"] if description is None else description,
               b["issuer_name"] if issuer_name is None else issuer_name)
        self._texts(*new)
        if new == (b["name"], b["description"], b["issuer_name"]):
            return
        month = _day(now)[:7]
        edits = b["edits"] if b["edits_month"] == month else 0
        if edits >= EDITS_PER_MONTH:
            raise BadgeError(f"A badge can be edited at most {EDITS_PER_MONTH} times a month.")
        self._tx(lambda db: db.execute(
            "UPDATE badges SET name=?, description=?, issuer_name=?, version=version+1, edits_month=?, edits=? "
            "WHERE number=?", (*new, month, edits + 1, number)))

    def end(self, issuer: str, number, now) -> None:
        """End a badge: it takes no new holders now, and its holdings and invites go at the next daily update."""
        self._owned(issuer, number, now)
        self._tx(lambda db: db.execute("UPDATE badges SET ends_on=? WHERE number=?", (_day(now), number)))

    @staticmethod
    def _notice(db, how: str, day: str, where: str, args: tuple) -> None:
        """Before holdings are deleted: a notice kept for each of their holders, under the holding's own keyed hash (so
        it reaches them at their next sign-in, after a restart too), naming the badge and how it ended, never anyone
        else. Read by notices_of; gone after NOTICE_DAYS or with the account."""
        db.execute("INSERT INTO badge_notices(badge, holder_key, name, how, day) SELECT h.badge, h.holder_key, b.name, "
                   f"?, ? FROM badge_holdings h JOIN badges b ON b.number=h.badge WHERE {where}", (how, day, *args))

    def revoke(self, number, now) -> bool:
        """Belong removes a whole badge (the admin panel), at once: its holdings and invites deleted, the row kept as
        revoked. Whether there was a badge to revoke. Holders keep their accounts."""
        b = self._badge(number)
        if b is None or b["status"] not in ("live", "seeded"):
            return False

        def gone(db):
            self._notice(db, "removed by Belong", _day(now), "h.badge=?", (number,))
            db.execute("DELETE FROM badge_holdings WHERE badge=?", (number,))
            db.execute("DELETE FROM badge_invites WHERE badge=?", (number,))
            db.execute("UPDATE badges SET status='revoked', ended_on=? WHERE number=?", (_day(now), number))
        self._tx(gone, delete=True)
        return True

    def end_all_of(self, issuer: str, now) -> int:
        """An issuer's account is deleted: every badge of theirs ends at once (holdings and invites deleted) and its row
        keeps only its number (status deleted), so a number is never given again. How many badges."""
        ik = self.issuer_key(issuer)

        def gone(db):
            numbers = [r[0] for r in db.execute("SELECT number FROM badges WHERE issuer_key=?", (ik,))]
            for n in numbers:
                self._notice(db, "ended by its issuer", _day(now), "h.badge=?", (n,))
                db.execute("DELETE FROM badge_holdings WHERE badge=?", (n,))
                db.execute("DELETE FROM badge_invites WHERE badge=?", (n,))
                db.execute("UPDATE badges SET issuer_key=NULL, name='', description='', issuer_name='', "
                           "status='deleted', holders_text=NULL, ended_on=? WHERE number=?", (_day(now), n))
            return len(numbers)
        return self._tx(gone, delete=True)

    def issues_live(self, issuer: str) -> bool:
        """Does this account issue a badge that hasn't ended or been revoked (its holders would lose it with the
        account)?"""
        return bool(self._rows("SELECT number FROM badges WHERE issuer_key=? AND status='live' LIMIT 1",
                               (self.issuer_key(issuer),)))

    def badges_of(self, issuer: str) -> list:
        """The issuer's own badges and invites, for the dashboard: counts only as the daily snapshot floored them."""
        ik = self.issuer_key(issuer)
        out = []
        for b in self._rows("SELECT * FROM badges WHERE issuer_key=? ORDER BY created_on, number", (ik,)):
            invites = self._rows("SELECT id, label, use_limit, expires_on, enabled, uses_text FROM badge_invites "
                                 "WHERE badge=? ORDER BY created_on, id", (b["number"],))
            out.append({"number": b["number"], "name": b["name"], "description": b["description"],
                        "issuer_name": b["issuer_name"], "status": b["status"], "ends_on": b["ends_on"],
                        "holders": b["holders_text"] or "Fewer than 5", "counts_day": b["counts_day"],
                        "invites": [{"id": i["id"], "label": i["label"], "single_use": i["use_limit"] == 1,
                                     "use_limit": i["use_limit"], "expires_on": i["expires_on"],
                                     "enabled": bool(i["enabled"]),
                                     "uses": i["uses_text"] or ("Not used yet" if i["use_limit"] == 1
                                                                else "Fewer than 5")} for i in invites]})
        return out

    # -- invites -----------------------------------------------------------------------------------------------------

    def invite_new(self, issuer: str, number, label, now, single_use: bool = False, use_limit=None,
                   expires_on=None) -> tuple:
        """A new invite for one of the issuer's badges: (its id, its code), the code given once and kept only as a keyed
        hash."""
        self._owned(issuer, number, now)
        label = label.strip() if isinstance(label, str) else label
        if label:  # the memo is optional: without one the invite is named by its place, "Invite 3"
            problems = badge_text_problems(label, LABEL_MAX, check_words=False)
            if problems:
                raise BadgeError(f"The invite's memo can't be used: {problems[0]}.")
        elif label not in (None, ""):
            raise BadgeError("The invite's memo can't be used.")
        limit = 1 if single_use is True else use_limit
        if limit is not None and not (isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= 100_000):
            raise BadgeError("A use limit is a whole number from 1.")
        expires = self._end_day(expires_on, now)
        code = new_code()

        def make(db):
            made = db.execute("SELECT COUNT(*) FROM badge_invites WHERE badge=?", (number,)).fetchone()[0]
            if made >= INVITES_PER_BADGE:
                raise BadgeError(f"At most {INVITES_PER_BADGE} invites per badge.")
            iid = secrets.token_hex(8)
            db.execute("INSERT INTO badge_invites(id, badge, label, code_hash, use_limit, expires_on, enabled, "
                       "created_on) VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                       (iid, number, label or f"Invite {made + 1}", code_hash(self._key, code), limit, expires, _day(now)))
            return iid
        return self._tx(make), code

    def _invite(self, number, invite) -> dict:
        rows = self._rows("SELECT * FROM badge_invites WHERE id=? AND badge=?", (str(invite), number))
        if not rows:
            raise BadgeError("No such invite.")
        return rows[0]

    def invite_enable(self, issuer: str, number, invite, on: bool, now) -> None:
        self._owned(issuer, number, now)
        self._invite(number, invite)
        self._tx(lambda db: db.execute("UPDATE badge_invites SET enabled=? WHERE id=?", (int(on is True), invite)))

    def invite_replace(self, issuer: str, number, invite, now) -> str:
        """A new code for an invite (the old one stops working at once): the new code, given once."""
        self._owned(issuer, number, now)
        self._invite(number, invite)
        code = new_code()
        self._tx(lambda db: db.execute("UPDATE badge_invites SET code_hash=? WHERE id=?",
                                       (code_hash(self._key, code), invite)))
        return code

    def remove_by_invite(self, issuer: str, number, invite, now) -> None:
        """Remove whoever holds the badge through this invite (a single-use invite stands for one person): at the next
        daily update. The reply never says how many."""
        self._owned(issuer, number)
        self._invite(number, invite)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='removing' WHERE badge=? AND invite=? "
                                       "AND state!='removing'", (number, invite)))

    def _usable(self, code, now):
        """The invite and its badge for a code that works now, or None: the code's form, its keyed hash, switched on,
        the badge live (or the demo's seeded one) with no end day reached, not expired, uses under its limit."""
        code = normalize_code(code)
        if code is None:
            return None
        rows = self._rows("SELECT i.*, b.status AS b_status, b.ends_on AS b_ends, b.issuer_key AS b_issuer, "
                          "b.version AS b_version, b.name AS b_name, b.description AS b_description, "
                          "b.issuer_name AS b_issuer_name FROM badge_invites i JOIN badges b ON b.number=i.badge "
                          "WHERE i.code_hash=?", (code_hash(self._key, code),))
        if not rows:
            return None
        return rows[0] if invite_open(rows[0], _day(now)) else None

    def preview(self, code, account: str, now, address=None) -> dict:
        """What the accept screen shows for a code: the badge's number, name, issuer name and description. BadgeError
        "That code doesn't work." for every failure, each one counted (Attempts); past the cap, the same words without
        a lookup."""
        if not self.attempts.allow(account, address):
            raise BadgeError(CODE_FAILS)
        i = self._usable(code, now)
        if i is None:
            self.attempts.failed(account, address)
            raise BadgeError(CODE_FAILS)
        return {"number": i["badge"], "name": i["b_name"], "issuer_name": i["b_issuer_name"],
                "description": i["b_description"]}

    def accept(self, code, account: str, now, address=None) -> int:
        """Accept the badge a code offers: a pending holding (it counts from the next tick) and one more use of the
        invite, in one transaction. Its number. Never the issuer's own account; never twice."""
        if not self.attempts.allow(account, address):
            raise BadgeError(CODE_FAILS)
        i = self._usable(code, now)
        if i is None:
            self.attempts.failed(account, address)
            raise BadgeError(CODE_FAILS)
        if issued_by(i["b_issuer"], self.issuer_key(account)):
            raise BadgeError("You issued this badge, so you can't hold it.")
        number, hk = i["badge"], self.holder_key(i["badge"], account)

        def take(db):
            if db.execute("SELECT 1 FROM badge_holdings WHERE badge=? AND holder_key=?", (number, hk)).fetchone():
                raise BadgeError("You already hold this badge.")
            cur = db.execute("UPDATE badge_invites SET uses=uses+1 WHERE id=? AND (use_limit IS NULL OR uses<use_limit)",
                             (i["id"],))
            if cur.rowcount != 1:
                raise BadgeError(CODE_FAILS)
            db.execute("INSERT INTO badge_holdings(badge, holder_key, invite, state, version) VALUES (?, ?, ?, "
                       "'pending', ?)", (number, hk, i["id"], i["b_version"]))
        self._tx(take)
        return number

    # -- the holder's own --------------------------------------------------------------------------------------------

    def _holding(self, number, account: str):
        if not isinstance(number, int) or isinstance(number, bool):
            return None
        rows = self._rows("SELECT * FROM badge_holdings WHERE badge=? AND holder_key=?",
                          (number, self.holder_key(number, account)))
        return rows[0] if rows else None

    def leave(self, number, account: str) -> None:
        """The holder leaves: their holding goes at the next tick."""
        if self._holding(number, account) is None:
            raise BadgeError(NO_SUCH_BADGE)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='leaving' WHERE badge=? AND holder_key=? AND "
                                       "state!='removing'", (number, self.holder_key(number, account))))

    def confirm(self, number, account: str) -> None:
        """The holder keeps a badge whose issuer changed its wording: their holding agrees to the wording as it is now
        and counts again from the next tick."""
        h, b = self._holding(number, account), self._badge(number)
        if h is None or b is None or h["state"] != "paused":
            raise BadgeError(NO_SUCH_BADGE)
        self._tx(lambda db: db.execute("UPDATE badge_holdings SET state='pending', version=? WHERE badge=? AND "
                                       "holder_key=?", (b["version"], number, h["holder_key"])))

    def holdings_of(self, account: str) -> list:
        """This account's own holdings, for its own phone only: number, name, issuer name, description and state
        ("pending", "live", "paused" or "leaving"; one being removed reads as live until it goes)."""
        out = []
        for b in self._rows("SELECT * FROM badges WHERE status IN ('live', 'seeded') ORDER BY number"):
            h = self._holding(b["number"], account)
            if h is None:
                continue
            state = "live" if h["state"] == "removing" else h["state"]
            out.append({"number": b["number"], "name": b["name"], "issuer_name": b["issuer_name"],
                        "description": b["description"], "state": state, "version": h["version"]})
        return out

    def notices_of(self, account: str) -> list:
        """This account's own notices of badges it no longer holds, oldest first: [{number, name, how, day}]. For its
        own phone only."""
        out = []
        for (n,) in [(r["number"],) for r in self._rows("SELECT number FROM badges")]:
            out += [({"number": n, "name": r["name"], "how": r["how"], "day": r["day"]}, r["rowid"]) for r in self._rows(
                "SELECT name, how, day, rowid FROM badge_notices WHERE badge=? AND holder_key=?",
                (n, self.holder_key(n, account)))]
        return [x for x, _ in sorted(out, key=lambda e: (e[0]["day"], e[1]))]  # in the order they were written

    def held_by(self, account: str) -> list:
        """The badges this account holds now and that count for matching: [(number, the day it went live)]: holdings
        that went live at a batch, until the batch that deletes them (being left counts until the next tick, being
        removed until the daily update)."""
        out = []
        for b in self._rows("SELECT number, version FROM badges WHERE status IN ('live', 'seeded') ORDER BY number"):
            h = self._holding(b["number"], account)
            if h is not None and h["state"] in ("live", "removing", "leaving") and h["held_on"]:
                out.append((b["number"], h["held_on"]))
        return out

    def forget_holder(self, account: str) -> int:
        """An account is deleted: every holding of it, gone at once (overwritten). How many."""
        numbers = [r["number"] for r in self._rows("SELECT number FROM badges")]
        keys = [(n, self.holder_key(n, account)) for n in numbers]

        def gone(db):
            db.executemany("DELETE FROM badge_notices WHERE badge=? AND holder_key=?", keys)
            return sum(db.execute("DELETE FROM badge_holdings WHERE badge=? AND holder_key=?", k).rowcount for k in keys)
        return self._tx(gone, delete=True)

    # -- the batches -------------------------------------------------------------------------------------------------

    def tick(self, now, day: str = None) -> None:
        """Every TICK_MINUTES (real time): accepted and confirmed holdings go live (from `day`, or today), and holdings
        their holders left are deleted."""
        live_from = day or _day(now)

        def run(db):
            db.execute("UPDATE badge_holdings SET state='live', held_on=COALESCE(held_on, ?) WHERE state='pending'",
                       (live_from,))
            self._notice(db, "you left", _day(now), "h.state='leaving'", ())
            db.execute("DELETE FROM badge_holdings WHERE state='leaving'")
        self._tx(run, delete=True)

    def daily(self, now) -> None:
        """Once a day at DAILY_HOUR UTC: the issuers' removals by invite, badges whose end day has come (their holdings
        and invites deleted, the row kept as ended), holdings of an older wording paused until confirmed; then the
        floored count snapshot (only the latest kept)."""
        today = _day(now)

        def run(db):
            # The day it ran, kept with the badges, so a restart or a reset never runs it again the same day.
            db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('badge_daily_on', ?)", (today,))
            db.execute("DELETE FROM badge_notices WHERE day<?", (_day_before(today, NOTICE_DAYS),))
            self._notice(db, "removed by its issuer", today, "h.state='removing'", ())
            db.execute("DELETE FROM badge_holdings WHERE state='removing'")
            for (n,) in db.execute("SELECT number FROM badges WHERE status='live' AND ends_on IS NOT NULL AND "
                                   "ends_on<=?", (today,)).fetchall():
                self._notice(db, "ended by its issuer", today, "h.badge=?", (n,))
                db.execute("DELETE FROM badge_holdings WHERE badge=?", (n,))
                db.execute("DELETE FROM badge_invites WHERE badge=?", (n,))
                db.execute("UPDATE badges SET status='ended', ended_on=? WHERE number=?", (today, n))
            db.execute("UPDATE badge_holdings SET state='paused' WHERE state IN ('live', 'pending') AND version < "
                       "(SELECT version FROM badges WHERE number=badge_holdings.badge)")
            for (n,) in db.execute("SELECT number FROM badges WHERE status IN ('live', 'seeded')").fetchall():
                held = db.execute("SELECT COUNT(*) FROM badge_holdings WHERE badge=? AND state IN ('live', 'paused')",
                                  (n,)).fetchone()[0]
                db.execute("UPDATE badges SET holders_text=?, counts_day=? WHERE number=?", (floor_count(held), today, n))
            for row in db.execute("SELECT id, use_limit, uses FROM badge_invites").fetchall():
                text = ("Used" if row[2] else "Not used yet") if row[1] == 1 else floor_count(row[2])
                db.execute("UPDATE badge_invites SET uses_text=? WHERE id=?", (text, row[0]))
            self._public_daily(db, today)
        self._tx(run, delete=True)

    def last_daily(self):
        """The day the daily update last ran on this store, or None."""
        rows = self._rows("SELECT value FROM meta WHERE key='badge_daily_on'")
        return rows[0]["value"] if rows else None

    @staticmethod
    def daily_due(last_day, now) -> bool:
        """Is the daily update due: not yet run today and past DAILY_HOUR UTC."""
        t = datetime.fromisoformat(str(now).rstrip("Z"))
        return last_day != t.date().isoformat() and t.hour >= DAILY_HOUR

    @staticmethod
    def tick_due(last, now) -> bool:
        t = datetime.fromisoformat(str(now).rstrip("Z"))
        return last is None or t - datetime.fromisoformat(str(last).rstrip("Z")) >= timedelta(minutes=TICK_MINUTES)

    # -- Belong's own --------------------------------------------------------------------------------------------------

    def numbers(self) -> list:
        """Every live or seeded badge's number (the session's token map)."""
        return [r["number"] for r in self._rows("SELECT number FROM badges WHERE status IN ('live', 'seeded')")]

    def find(self, number):
        """For Belong's admin panel: a live (or seeded) badge's number, name and issuer name (what anyone it was offered
        to saw), or None. Never its holders."""
        b = self._badge(number)
        if b is None or b["status"] not in ("live", "seeded"):
            return None
        return {"number": b["number"], "name": b["name"], "issuer_name": b["issuer_name"], "status": b["status"]}

    def seed_demo(self, name: str, description: str, issuer_name: str, now):
        """The demo's seeded badge, made once per database (no issuer account, status seeded): its number, or None once
        Belong revoked it (it is never made again in that database)."""
        def make(db):
            row = db.execute("SELECT number, status FROM badges WHERE issuer_key IS NULL AND status IN ('seeded', "
                             "'revoked') AND name!='' ORDER BY status DESC LIMIT 1").fetchone()
            if row is not None:
                return row[0] if row[1] == "seeded" else None
            while True:
                number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                if db.execute("SELECT 1 FROM badges WHERE number=?", (number,)).fetchone() is None:
                    break
            db.execute("INSERT INTO badges(number, issuer_key, name, description, issuer_name, version, status, "
                       "created_on) VALUES (?, NULL, ?, ?, ?, 1, 'seeded', ?)",
                       (number, name, description, issuer_name, _day(now)))
            return number
        return self._tx(make)

    def seeded_invite(self, number, label: str, now) -> str:
        """The seeded badge's one invite (many uses, no expiry), its code replaced each time the demo starts: the new
        code, given once (to the presenter's panel). BadgeError for a badge that isn't the seeded one."""
        b = self._badge(number)
        if b is None or b["status"] != "seeded":
            raise BadgeError(NO_SUCH_BADGE)
        code = new_code()

        def make(db):
            row = db.execute("SELECT id FROM badge_invites WHERE badge=? ORDER BY created_on, id LIMIT 1",
                             (number,)).fetchone()
            if row is None:
                db.execute("INSERT INTO badge_invites(id, badge, label, code_hash, use_limit, expires_on, enabled, "
                           "created_on) VALUES (?, ?, ?, ?, NULL, NULL, 1, ?)",
                           (secrets.token_hex(8), number, label, code_hash(self._key, code), _day(now)))
            else:
                db.execute("UPDATE badge_invites SET code_hash=?, enabled=1 WHERE id=?",
                           (code_hash(self._key, code), row[0]))
        self._tx(make)
        return code

    def counts(self) -> dict:
        """Exact counts for Belong's admin panel only: badges by status and holdings in all. Never a person."""
        by = {r["status"]: r["n"] for r in self._rows("SELECT status, COUNT(*) AS n FROM badges GROUP BY status")}
        held = self._rows("SELECT COUNT(*) AS n FROM badge_holdings")[0]["n"]
        return {"live": by.get("live", 0) + by.get("seeded", 0), "ended": by.get("ended", 0),
                "revoked": by.get("revoked", 0), "holdings": held}

    # -- public badges (the module docstring's "Public badges") ------------------------------------------------------

    def asker_key(self, ref: str, account: str) -> str:
        return self._h("ask", ref, account)

    def public_ask(self, account: str, name, proof, lapses, now, threshold: int, kinds=None) -> dict:
        """One ask for a public badge, with the name and proof the person's agent chose: {"ref", "outcome", "reason",
        "state"}. outcome: "refused" (the fixed rule on the name or
        the proof, kinds being those Belong can check now, a badge Belong removed, or one this account's own ask already saw
        refused: the same words either way, the reason a REFUSALS code; ref None for the fixed rule, which stores
        nothing; a name someone else asked for and Belong refused starts a new proposal, read like any new name),
        "asked" (counted: a new proposal and one others asked for read
        the same), "applied" (it exists already: their application started at once), "already" (this account asked
        before, or already has an application under way or holds it) or "full" (a new ask or application would give
        them more than PUBLIC_BADGES_MAX not over: nothing is made, ref None; they withdraw or leave one first)."""
        day = _day(now)
        name = public_display(name)

        self._settle_active(account)  # a holding not settled yet counts as it will show

        def run(db):
            mine = [(r[0], self.asker_key(r[0], account)) for r in db.execute("SELECT ref FROM public_badges")]
            full = lambda: self._open_count(db, mine) >= PUBLIC_BADGES_MAX
            code = public_name_problem(name) or public_proof_problem(proof, lapses, PROOF_KINDS if kinds is None else kinds)
            if code:
                return {"ref": None, "outcome": "refused", "reason": code, "state": None}
            asked = ",".join(k for k in PROOF_KINDS if k in proof)
            key = public_key(name)
            got = db.execute("SELECT * FROM public_badges WHERE name_key=?", (key,)).fetchone()
            for old in db.execute("SELECT ref, why FROM public_badges WHERE state='refused' AND (name_key=? OR "
                                  "substr(name_key, 1, ?)=?)", (key, len(key) + 1, key + "|")).fetchall():
                if got is not None and got["state"] == "made":
                    break
                if old["why"] != "not_opened" and db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?",
                              (old["ref"], self.asker_key(old["ref"], account))).fetchone():
                    # their own ask was refused: the same answer again, whatever others asked since
                    return {"ref": old["ref"], "outcome": "refused", "reason": old["why"] or "unchecked",
                            "state": "refused"}
            if got is not None and got["state"] == "made":
                # It exists: the ask is their application, started at once (one per person per badge; a closed one
                # starts again).
                ak = self.asker_key(got["ref"], account)
                app = db.execute("SELECT state, why, wrong FROM public_badge_apps WHERE ref=? AND app_key=?",
                                 (got["ref"], ak)).fetchone()
                if app is not None and app["state"] != "closed":
                    return {"ref": got["ref"], "outcome": "already", "reason": None, "state": "made"}
                if app is not None and app["why"] in APP_FINAL:  # stands until its retention deletes it
                    return {"ref": got["ref"], "outcome": "refused", "reason": app["why"], "state": "made"}
                if full():
                    return {"ref": None, "outcome": "full", "reason": None, "state": None}
                wrong = min(int(app["wrong"] or 0), RESEND_MOST - 1) if app is not None else 0
                db.execute("INSERT OR REPLACE INTO public_badge_apps(ref, app_key, state, started_on, wrong, code_salt) "
                           "VALUES (?, ?, ?, ?, ?, ?)", (got["ref"], ak, APP_START, day, wrong, secrets.token_hex(16)))
                return {"ref": got["ref"], "outcome": "applied", "reason": None, "state": "made"}
            if got is not None and got["state"] == "refused":
                # Someone else's refused proposal is never told apart from a new name (it would say that someone asked
                # for it): the refused one keeps its answer for its own askers under a key no name has, and this ask
                # starts a new proposal that Belong's review sees afresh.
                db.execute("UPDATE public_badges SET name_key=? WHERE ref=?", (f"{key}|{got['ref']}", got["ref"]))
                got = None
            elif got is not None and got["state"] == "removed":  # a badge Belong made and removed: public
                return {"ref": got["ref"], "outcome": "refused", "reason": got["why"] or "unchecked",
                        "state": "refused"}
            if got is not None and db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?", (
                    got["ref"], self.asker_key(got["ref"], account))).fetchone():
                return {"ref": got["ref"], "outcome": "already", "reason": None, "state": got["state"]}
            if full():
                return {"ref": None, "outcome": "full", "reason": None, "state": None}
            if got is None:
                ref = secrets.token_hex(6)
                db.execute("INSERT INTO public_badges(ref, name, name_key, state, proposed_on, asked_proof, asked_lapses) "
                           "VALUES (?, ?, ?, 'waiting', ?, ?, ?)", (ref, name, key, day, asked, int(lapses)))
                state = "waiting"
            else:
                ref, state = got["ref"], got["state"]
            ak = self.asker_key(ref, account)
            if db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, ak)).fetchone():
                return {"ref": ref, "outcome": "already", "reason": None, "state": state}
            db.execute("INSERT INTO public_badge_asks(ref, asker_key, wording, proof, lapses, asked_on) VALUES (?, ?, ?, "
                       "?, ?, ?)", (ref, ak, name, asked, int(lapses), day))
            if state == "waiting" and self._interest(db, ref) >= threshold:
                db.execute("UPDATE public_badges SET state='reviewing' WHERE ref=?", (ref,))
                state = "reviewing"
            return {"ref": ref, "outcome": "asked", "reason": None, "state": state}
        return self._tx(run)

    @staticmethod
    def _open_count(db, mine) -> int:
        """Inside a transaction: how many of one person's public badges are not over, mine being (ref, their keyed
        hash) for every proposal: asked for and still waiting to open (waiting or in review), or an application waiting
        for proof, being checked or held and turned on of a badge that is made. Closed and refused ones, and one held
        and turned off, don't count."""
        n = 0
        for ref, key in mine:
            row = db.execute("SELECT state FROM public_badges WHERE ref=?", (ref,)).fetchone()
            if row is None:
                continue
            if row["state"] in ("waiting", "reviewing"):
                n += db.execute("SELECT 1 FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, key)).fetchone() \
                    is not None
            elif row["state"] == "made":
                n += db.execute("SELECT 1 FROM public_badge_apps WHERE ref=? AND app_key=? AND (state IN ('proof', "
                                "'checking') OR (state='held' AND COALESCE(active, 1)=1))", (ref, key)).fetchone() \
                    is not None
        return n

    def _held_of(self, db, account) -> list:
        """Inside a transaction or a read: this account's held public badges of made badges, as [(ref, key, active,
        decided_on)], active 1, 0 or None (not settled yet)."""
        out = []
        for (ref,) in db.execute("SELECT ref FROM public_badges WHERE state='made' ORDER BY ref").fetchall():
            key = self.asker_key(ref, account)
            row = db.execute("SELECT active, decided_on FROM public_badge_apps WHERE ref=? AND app_key=? AND "
                             "state='held'", (ref, key)).fetchone()
            if row is not None:
                out.append((ref, key, row["active"], row["decided_on"] or ""))
        return out

    def _settle_active(self, account) -> None:
        """This account's holdings with no active flag yet (a new grant, or one kept from before flags were kept) get
        one, oldest grant first: on while fewer than ACTIVE_MAX of theirs are on, else off. Writes only when one needs
        it."""
        if account is None:
            return
        with self.store._lock:
            if not any(h[2] is None for h in self._held_of(self.store._db, account)):
                return

        def run(db):
            held = self._held_of(db, account)
            on = sum(1 for h in held if h[2] == 1)
            for ref, key, _, _ in sorted((h for h in held if h[2] is None), key=lambda h: (h[3], h[0])):
                db.execute("UPDATE public_badge_apps SET active=? WHERE ref=? AND app_key=?",
                           (int(on < ACTIVE_MAX), ref, key))
                on += on < ACTIVE_MAX
        self._tx(run)

    def public_set_active(self, account: str, ref, active) -> None:
        """Turn one of their own held public badges on (shown on their profile) or off (still held, never shown or
        used). Turning one on while ACTIVE_MAX of theirs are on is refused (BadgeError ACTIVE_FULL); one that isn't a
        badge they hold, or a value that isn't a yes or no, is refused too (ACTIVE_NONE). Nothing else changes: it keeps
        its days and lapses by its own rules."""
        if not isinstance(ref, str) or not _REF.fullmatch(ref) or type(active) is not bool:
            raise BadgeError(ACTIVE_NONE)
        self._settle_active(account)
        key = self.asker_key(ref, account)

        def run(db):
            held = self._held_of(db, account)
            mine = next((h for h in held if h[0] == ref and h[1] == key), None)
            if mine is None:
                return ACTIVE_NONE
            if active and mine[2] != 1 and sum(1 for h in held if h[2] == 1) >= ACTIVE_MAX:
                return ACTIVE_FULL
            db.execute("UPDATE public_badge_apps SET active=? WHERE ref=? AND app_key=?", (int(active), ref, key))
            return None
        problem = self._tx(run)
        if problem:
            raise BadgeError(problem)

    @staticmethod
    def _interest(db, ref: str) -> int:
        return db.execute("SELECT COUNT(*) FROM public_badge_asks WHERE ref=?", (ref,)).fetchone()[0]

    def _place_fields(self, row: dict, ref: str, a, now) -> None:
        """An application waiting for proof of a badge proven by anything but answers: its place and what proves it
        there (see public_applications_of), written into its row."""
        c = place_country(a["place_country"])
        r = a["place_region"] if c else None
        if c is None:
            row["place_ask"] = "country"  # place_hint: the caller's (their own shown country), never the store's
            return
        with self.store._lock:
            state, regions, done = self._app_place(self.store._db, ref, c, r, a["place_at"], now)
        row["place"] = {"country": c, "region": r if state not in ("region",) and r else None}
        if state == "region":
            row["place_ask"], row["regions"] = "region", regions
            return
        row["place_state"] = state
        if state == "no":  # not granted there: they may pick another place
            row["place_ask"] = "country"
        if state != "done":
            return
        items = stored_checklist(done["checklist"])
        docs = stored_list(done["documents"], DOCUMENTS_MIN, DOCUMENTS_MAX, DOCUMENT_MAX)
        guide = done["guide"] if isinstance(done["guide"], str) and 0 < len(done["guide"]) <= GUIDE_MAX else None
        if items is None or docs is None or guide is None:
            row["place_state"] = "failed"
            return
        row["guide"], row["checklist"], row["documents"], row["where"] = guide, items, docs, None
        row["register"] = done["register"] if isinstance(done["register"], str) and done["register"] else None

    def public_applications_of(self, account: str, now=None) -> list:
        """This account's own applications for public badges, for its own phone only: [{ref, name, state, proof, why,
        until, guide, questions, again, again_part, short, late, proven, about, checklist, where, missing}]. state: "waiting" (they
        asked; the badge isn't open yet: the name and proof their agent chose), "proof" (send proof), "checking" (being
        checked) or "held" (they hold it). One that is over (Belong refused the badge, or the application closed for any
        reason) is never here: it is deleted from their view at once, and their own agent says why once
        (public_closures_of, public_outcome); why is always None. proof: {kinds, lapses, together}, Belong's own once
        the badge is made (together: whether its kinds are needed together, never while waiting). until: the day a held badge that lapses runs out, else None. While waiting for proof only: guide,
        the one line that says what to send (send_words: the badge's own, or fixed words), questions, a questionnaire
        badge's questions (or None), again, the SENT_BACK code it waits for proof again for (or None), again_part,
        which part of what they sent it was about (PROOF_PARTS, only with a PART_CODES code, or None), and short, for
        answers sent back, one SHORT_CODES code or None per question (stored_short). late: whether a check of it gave no
        verdict yet and is being tried again (CHECK_LATE), only while being checked. proven: how a held badge was proven
        (proven_line), only while held, from the kinds and severity recorded when it was granted (a held row's proof
        kinds are those too), so a later re-review never changes what a holding says. about: the line saying what the
        badge means (its setup's, the same for everyone), only while held. checklist: what its proof must show (its
        setup's, or None: the fixed words of its kinds say it), only while waiting for proof on a badge not proven by
        answers; where: where its proof comes from in the main countries that grant it (its setup's, the same for
        everyone: stored_where, or None), only then too; missing: the checklist items its last proof didn't show
        (missing_lines), only after one that didn't
        show it. code and sites: for a badge proven by a code on a public profile, only while waiting for proof, the
        application's own one-time code (profile_code) and the sites its setup named (stored_sites, or None), else None.
        Never a count, never anyone else's.
        Where they hold it (badges proven by anything but answers, only while waiting for proof): place, their own
        {country, region} once picked (region None until one is); place_ask, what the card asks first: "country" (none
        picked yet, or Belong found it isn't granted where they picked) or "region" (their country grants it region by
        region: regions, the names its research gave); place_hint, always None here (the caller fills it, only while the
        country is asked and never picked, with the country they show on their own info, for the card to start on);
        Only for a badge whose setup is done and says what proves it depends on where its holder holds it (by_place);
        otherwise all of these stay None and the card goes straight to the badge's own words. id_checked: always False
        here (the caller sets it, only while waiting for proof of a badge that takes an identity document, when the
        applicant's own ID check gives a verified name: then the card asks no identity document's photo).
        place_state: "looking" (its research not done yet: the card shows only that it is looking), "done" (that
        place's own line, checklist and documents, and its register phrase or None, in place of the badge's own and of
        where; documents, register), "no", "anywhere" (a status not tied to any country) or "failed" (the badge's own
        words show)."""
        self._settle_active(account)
        out = []
        for b in self._rows("SELECT * FROM public_badges WHERE state IN ('waiting', 'reviewing', 'made', 'refused', "
                            "'removed') ORDER BY proposed_on, ref"):
            key = self.asker_key(b["ref"], account)
            app = self._rows("SELECT state, why, until, again, again_part, short, tries, proven_kinds, proven_severity, "
                             "proven_together, missing, code_salt, place_country, place_region, place_at, active FROM "
                             "public_badge_apps "
                             "WHERE ref=? AND app_key=?", (b["ref"], key))
            mine = self._rows("SELECT wording, proof, lapses FROM public_badge_asks WHERE ref=? AND asker_key=?",
                              (b["ref"], key))
            proof = lambda src: {"kinds": [k for k in (src["proof"] or "").split(",") if k in PROOF_KINDS],
                                 "lapses": bool(src["lapses"]),
                                 "together": bool(src["together"]) if "together" in src.keys() else False}
            none = {"guide": None, "questions": None, "again": None, "again_part": None, "short": None, "late": False, "proven": None,
                    "about": None, "checklist": None, "where": None, "missing": None, "code": None, "sites": None,
                    "place": None, "place_ask": None, "place_hint": None, "regions": None, "place_state": None,
                    "documents": None, "register": None, "id_checked": False, "active": None}
            if b["state"] in ("waiting", "reviewing") and mine:
                row = {"name": mine[0]["wording"], "state": "waiting", "proof": proof(mine[0]), "why": None, "until": None,
                       **none}
            elif b["state"] == "made" and app and app[0]["state"] in ("proof", "checking", "held"):
                a = app[0]
                state = a["state"]
                if state == "checking" and (b["ref"], key) not in self._proofs:
                    state = "proof"  # its proof was lost (a restart): they send it again
                row = {"name": b["name"], "state": state, "proof": proof(b), "why": None,
                       "until": a["until"] if state == "held" and _DAY.fullmatch(str(a["until"] or "")) else None,
                       **none}
                if state == "proof":  # what to send, the same for everyone, and why the last proof was sent back
                    row["guide"], row["questions"] = send_words(proof(b)["kinds"], b["guide"], b["questions"], b["setup"],
                                                                bool(b["together"]))
                    row["again"] = a["again"] if a["again"] in SENT_BACK else None
                    if row["again"] in PART_CODES and a["again_part"] in PROOF_PARTS \
                            and part_fits(a["again_part"], row["proof"]["kinds"], row["proof"]["together"]):
                        row["again_part"] = a["again_part"]  # which part of what they sent it was about
                    if row["again"] == ANSWERS_SHORT and row["questions"] is not None:
                        row["short"] = stored_short(a["short"], len(row["questions"]))
                    if row["questions"] is None:  # what its proof must show, the badge's own checked words
                        row["checklist"] = stored_checklist(b["checklist"])
                        row["where"] = stored_where(b["where_list"])
                    if QUESTIONS not in row["proof"]["kinds"] and b["setup"] == "done" and b["by_place"] == 1:
                        self._place_fields(row, b["ref"], a, now)  # where they hold it, and what proves it there
                    if row["again"] == "not_shown" and row["checklist"] is not None:
                        row["missing"] = missing_lines(row["checklist"], stored_missing(a["missing"],
                                                                                        len(row["checklist"]))) or None
                    sites = stored_sites(b["sites"]) if PROFILE_CODE in row["proof"]["kinds"] else None
                    if sites is not None:  # their own code, and where a profile shows the badge (none: no setup's sites)
                        salt = a["code_salt"] or self._salted(b["ref"], key)
                        row["code"] = profile_code(self._key, b["ref"], key, salt)
                        row["sites"] = sites
                elif state == "checking":
                    row["late"] = bool(a["tries"])
                elif state == "held":  # how this holding was proven when granted, not how the badge is proven now
                    kinds = [k for k in (a["proven_kinds"] or "").split(",") if k in PROOF_KINDS]
                    if kinds:
                        together = bool(a["proven_together"]) and len(kinds) >= 2
                        row["proof"] = {"kinds": kinds, "lapses": bool(b["lapses"]), "together": together}
                        row["proven"] = proven_line(a["proven_severity"], kinds, together)
                    about = b["about"]
                    row["about"] = about if isinstance(about, str) and 0 < len(about) <= ABOUT_MAX else None
                    row["active"] = a["active"] != 0  # settled above; one not settled reads as it will show
            else:
                continue
            out.append({"ref": b["ref"], **row})
        return out[-200:]

    def _salted(self, ref, key) -> str | None:
        """An application from before profile codes, with no salt yet: one made now (random), kept on it. The salt."""
        salt = secrets.token_hex(16)
        done = self._tx(lambda db: db.execute("UPDATE public_badge_apps SET code_salt=? WHERE ref=? AND app_key=? AND "
                                              "code_salt IS NULL AND state IN ('proof', 'checking')",
                                              (salt, ref, key)).rowcount)
        if done:
            return salt
        rows = self._rows("SELECT code_salt FROM public_badge_apps WHERE ref=? AND app_key=?", (ref, key))
        return rows[0]["code_salt"] if rows else None

    def public_reevaluate(self, threshold: int) -> None:
        """The admin panel changed the number of people who must ask: waiting proposals that now have enough go to
        review, and ones in review not yet reviewed that no longer have enough wait again. Made, refused and removed
        ones stay as they are."""
        def run(db):
            for ref, state in db.execute("SELECT ref, state FROM public_badges WHERE state IN ('waiting', 'reviewing') "
                                         "AND reviewed_on IS NULL").fetchall():
                n = self._interest(db, ref)
                if state == "waiting" and n >= threshold:
                    db.execute("UPDATE public_badges SET state='reviewing' WHERE ref=?", (ref,))
                elif state == "reviewing" and n < threshold:
                    db.execute("UPDATE public_badges SET state='waiting' WHERE ref=?", (ref,))
        self._tx(run)

    def public_pending(self, now, limit=3) -> list:
        """Proposals waiting for Belong's review, not failed in the last REVIEW_RETRY_MINUTES, at most limit (None: all;
        no daily cap): [{ref, name, proof, lapses}], with the proof its first ask proposed."""
        left = float("inf") if limit is None else max(0, limit)
        out = []
        for r in self._rows("SELECT ref, name, asked_proof, asked_lapses, review_failed_at FROM public_badges WHERE "
                            "state='reviewing' AND reviewed_on IS NULL ORDER BY proposed_on, ref"):
            if len(out) >= left:
                break
            if r["review_failed_at"] and _minutes_since(r["review_failed_at"], now) < REVIEW_RETRY_MINUTES:
                continue
            out.append({"ref": r["ref"], "name": r["name"], "lapses": bool(r["asked_lapses"]),
                        "proof": [k for k in (r["asked_proof"] or "").split(",") if k in PROOF_KINDS]})
        return out

    def public_similar(self, key: str) -> list:
        """The names of made and asked-for public badges whose key is within 2 edits of this one (itself left out), at
        most 10: what Belong's review compares a new name against for look-alikes."""
        out = []
        for r in self._rows("SELECT name, name_key FROM public_badges WHERE state IN ('made', 'waiting', 'reviewing') "
                            "ORDER BY state='made' DESC, proposed_on LIMIT 5000"):
            if r["name_key"] != key and _edits(r["name_key"], key, 2) <= 2:
                out.append(r["name"])
            if len(out) >= 10:
                break
        return out

    def public_made_names(self, limit: int = None) -> list:
        """The names of the public badges Belong has made (public: anyone may know them), the oldest first, at most
        limit: what a person's agent is given to reuse a name that fits, so asks for one badge come together. Never a
        name still waiting for interest or review."""
        return [r["name"] for r in self._rows("SELECT name FROM public_badges WHERE state='made' ORDER BY made_on, ref "
                                              "LIMIT ?", (int(limit or MADE_NAMES_MAX),))]

    def public_refs(self) -> list:
        """The ref of every public badge proposal in the store (for working out an account's own applications' keyed
        names, DemoSession._drop_country_requests): never who asked."""
        if self._store is None:
            return []
        return [r["ref"] for r in self._rows("SELECT ref FROM public_badges")]

    def public_row(self, ref):
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            return None
        rows = self._rows("SELECT * FROM public_badges WHERE ref=?", (ref,))
        return rows[0] if rows else None

    def public_decide(self, ref, verdict, by: str, now, rules=None):
        """Belong's decision on a proposal in review (its review agent's verdict as badge_review.read_review read it, or
        Belong staff's): ("approve", proof kinds, lapses, severity, together), ("refuse", code) or ("narrow", names). rules: the
        review rules' version it was decided under (badge_review.RULES_VERSION), kept with a made badge and with a
        refusal (so one the review agent judged under older rules is retired: public_refusals_retired). Each asker of a
        refused proposal is noted, in memory, for their own agent to say why once (_note_closed): nothing of it stays in
        their view. Taken only while it is still in review;
        an approval meets the fixed rule again first (a word added to the list since it was asked refuses it, by
        "rules"), then the badge is made with its proof kinds, its expiry rule and a new number. Returns the state it
        ends in ("made" or "refused"), or None if nothing changed. Made, every account that asked has an application
        started (APP_START: waiting for its proof), never a holding. Which kinds prove it, and whether together, are
        the approval's own (_approval: its shape alone)."""
        if by not in ("agent", "staff") or not isinstance(verdict, tuple) or not verdict:
            return None
        day = _day(now)
        narrower = None
        if verdict[0] == "approve":
            verdict = _approval(verdict)
            if verdict is None:
                return None
        elif verdict[0] == "narrow":  # too broad: refused, offering the narrower names that pass the fixed name rule
            names = verdict[1] if len(verdict) == 2 and isinstance(verdict[1], (list, tuple)) else None
            if names is None or not all(isinstance(n, str) for n in names):
                return None
            narrower = []
            for n in names:
                n = public_display(n)
                if not public_name_problem(n) and public_key(n) not in {public_key(x) for x in narrower}:
                    narrower.append(n)
            narrower = narrower[:NARROWER_MAX]
            verdict = ("refuse", TOO_BROAD)
        elif not (verdict[0] == "refuse" and len(verdict) == 2 and verdict[1] in REFUSALS):
            return None

        def run(db):
            row = db.execute("SELECT * FROM public_badges WHERE ref=?", (ref,)).fetchone()
            if row is None or row["state"] != "reviewing":
                return None
            version = int(rules) if isinstance(rules, int) and not isinstance(rules, bool) else None

            def told(code, choices=None):  # each asker's own agent says it once; nothing stays in their view
                for a in db.execute("SELECT asker_key, wording FROM public_badge_asks WHERE ref=?", (ref,)).fetchall():
                    self._note_closed(ref, a["asker_key"], a["wording"], code, choices)
            if narrower is not None:  # never the broad name again, under any spelling
                kept = [n for n in narrower if public_key(n) != public_key(row["name"])]
                db.execute("UPDATE public_badges SET state='refused', why=?, narrower=?, reviewed_on=?, reviewed_by=?, "
                           "rules=? WHERE ref=?", (TOO_BROAD, json.dumps(kept) if kept else None, day, by, version, ref))
                told(TOO_BROAD, kept)
                return "refused"
            if verdict[0] == "approve":
                code = public_name_problem(row["name"])
                if code:
                    db.execute("UPDATE public_badges SET state='refused', why=?, reviewed_on=?, reviewed_by='rules', "
                               "rules=? WHERE ref=?", (code, day, version, ref))
                    told(code)
                    return "refused"
                while True:
                    number = secrets.randbelow(9 * 10 ** (NUMBER_DIGITS - 1)) + 10 ** (NUMBER_DIGITS - 1)
                    if db.execute("SELECT 1 FROM badges WHERE number=? UNION ALL SELECT 1 FROM public_badges WHERE "
                                  "number=?", (number, number)).fetchone() is None:
                        break
                db.execute("UPDATE public_badges SET state='made', why=NULL, proof=?, lapses=?, severity=?, together=?, "
                           "rules=?, number=?, reviewed_on=?, made_on=?, reviewed_by=? WHERE ref=?",
                           (",".join(verdict[1]), int(verdict[2]), verdict[3], int(verdict[4]),
                            version, number, day, day, by, ref))
                # Everyone who asked gets an application, started now under the same keyed hash as their ask (no second
                # ask): each waits for its own proof, with a random salt of its own for its one-time profile code.
                # Making a badge never grants it to anyone.
                for a in db.execute("SELECT asker_key FROM public_badge_asks WHERE ref=?", (ref,)).fetchall():
                    db.execute("INSERT OR IGNORE INTO public_badge_apps(ref, app_key, state, started_on, code_salt) "
                               "VALUES (?, ?, ?, ?, ?)", (ref, a["asker_key"], APP_START, day, secrets.token_hex(16)))
                return "made"
            db.execute("UPDATE public_badges SET state='refused', why=?, reviewed_on=?, reviewed_by=?, rules=? WHERE ref=?",
                       (verdict[1], day, by, version, ref))
            told(verdict[1])
            return "refused"
        return self._tx(run)

    def public_rereviews_pending(self, now, version: int, limit: int = 3) -> list:
        """Made badges going back to Belong's review: decided under older review rules than version (or before rules had
        versions), or sent back with a RECHECKS code (public_recheck); not failed in the last REVIEW_RETRY_MINUTES, at
        most limit (no daily cap): [{ref, name, proof, lapses, severity, together, recheck}], with how it is proven now.
        Nothing about anyone."""
        left = max(0, limit)
        out = []
        for r in self._rows("SELECT ref, name, proof, lapses, severity, together, recheck, review_failed_at FROM public_badges "
                            "WHERE state='made' AND (rules IS NULL OR rules<? OR recheck IS NOT NULL) ORDER BY made_on, "
                            "ref", (int(version),)):
            if len(out) >= left:
                break
            if r["review_failed_at"] and _minutes_since(r["review_failed_at"], now) < REVIEW_RETRY_MINUTES:
                continue
            out.append({"ref": r["ref"], "name": r["name"], "lapses": bool(r["lapses"]),
                        "proof": [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS],
                        "severity": r["severity"] if r["severity"] in SEVERITIES else None,
                        "together": bool(r["together"]),
                        "recheck": r["recheck"] if r["recheck"] in RECHECKS else None})
        return out

    def public_recheck(self, ref, code, version: int) -> bool:
        """A made badge's proof said not to fit it (the setup step's SETUP_FITS answer, or MISFIT_APPLICANTS applicants
        sent back: public_misfits): it goes back to Belong's review with that RECHECKS code, at most once per review
        rules version, so nothing can send it back again and again. Whether it was sent back."""
        if code not in RECHECKS:
            return False
        return bool(self._tx(lambda db: db.execute(
            "UPDATE public_badges SET recheck=?, rechecked=?, review_failed_at=NULL, review_tries=0 WHERE ref=? AND "
            "state='made' AND recheck IS NULL AND (rechecked IS NULL OR rechecked<?)", (code, int(version), ref, int(version))).rowcount))

    def public_misfits(self, ref) -> int:
        """How many different applicants of a badge had a proof sent back as not fitting it (MISFIT) since its proof was
        last decided: their applications' keyed hashes counted, for the fixed threshold alone, never shown."""
        return self._rows("SELECT COUNT(*) AS n FROM public_badge_apps WHERE ref=? AND misfit=1", (ref,))[0]["n"]

    def public_redecide(self, ref, verdict, version: int, now):
        """Belong's review again of a made badge (public_rereviews_pending), its verdict read as strictly as a new one's
        (badge_review.read_review). An approval gives the badge those proof kinds (and whether together), expiry rule and severity, under this
        version (and the fixed rule on its name again: a name the rule now refuses keeps how it is proven); anything else,
        a refusal included, keeps how it is proven, marked reviewed under this version: a re-review never takes a badge
        away (that stays Belong staff's, public_remove) and never grants it to anyone. When the version is newer than
        the one the badge was decided under, it is marked reviewed under it; when its kinds, expiry or severity change, or
        its setup wasn't done under SETUP_RULES, its setup is done again (what to send, and a questionnaire's questions,
        under the rules now): applications waiting for proof see the new card,
        held badges keep holding, and one being checked goes back to waiting for proof (its proof dropped) when its kinds
        or its questions change, with BADGE_CHANGED as why it waits again. Held applications keep how they were proven
        (recorded when granted). Its applications' misfit marks are cleared, so a later signal counts afresh. A badge
        that would come out with no severity (one made before severities, whose review didn't give it one) keeps its
        setup and counts as a failed re-review (public_rereview_failed). Returns "changed", "kept", or None when it wasn't
        due or was left to be tried again."""
        verdict = _approval(verdict)
        approve = verdict is not None

        def run(db):
            row = db.execute("SELECT * FROM public_badges WHERE ref=? AND state='made'", (ref,)).fetchone()
            if row is None or not (row["rules"] is None or row["rules"] < version or row["recheck"] is not None):
                return None
            old_kinds = tuple(k for k in PROOF_KINDS if k in (row["proof"] or "").split(","))
            old_together = bool(row["together"])
            kinds, lapses, severity, together = old_kinds, bool(row["lapses"]), row["severity"], old_together
            if approve and not public_name_problem(row["name"]):
                kinds, lapses, severity, together = verdict[1:]
            if severity not in SEVERITIES:  # a badge from before severities that still has none: it keeps its setup
                return ("kept" if _rereview_failed(db, row, now, version) else None), False
            changed = (kinds, lapses, severity, together) != (old_kinds, bool(row["lapses"]), row["severity"],
                                                             old_together)
            # its setup is done again when what it is set up from changed, or it wasn't set up under the setup rules
            # now (a newer review version alone doesn't: the setup's inputs and prompt are the same, so it isn't paid twice)
            redo = changed or (row["setup_rules"] or 1) < SETUP_RULES
            db.execute("UPDATE public_badges SET proof=?, lapses=?, severity=?, together=?, rules=?, recheck=NULL, "
                       "review_failed_at=NULL, review_tries=0 WHERE ref=?",
                       (",".join(kinds), int(lapses), severity, int(together), int(version), ref))
            db.execute("UPDATE public_badge_apps SET misfit=0 WHERE ref=?", (ref,))
            if redo:
                db.execute("UPDATE public_badges SET setup=NULL, setup_tries=0, setup_failed_at=NULL, guide=NULL, "
                           "questions=NULL, about=NULL, checklist=NULL, where_list=NULL, sites=NULL, by_place=NULL "
                           "WHERE ref=?", (ref,))
                db.execute("DELETE FROM public_badge_places WHERE ref=?", (ref,))  # researched again for what it is now
                db.execute("UPDATE public_badge_apps SET missing=NULL WHERE ref=?", (ref,))
            asks_anew = kinds != old_kinds or together != old_together or (redo and QUESTIONS in kinds + old_kinds)
            if asks_anew:  # what was sent, or what it answered, no longer fits what the badge asks
                db.execute("UPDATE public_badge_apps SET again=NULL, again_part=NULL, short=NULL WHERE ref=? AND "
                           "state='proof'", (ref,))
                db.execute("UPDATE public_badge_apps SET state='proof', again=?, again_part=NULL, short=NULL, tries=0, failed_at=NULL "
                           "WHERE ref=? AND state='checking'", (BADGE_CHANGED, ref))
            return ("changed" if changed else "kept"), asks_anew
        got = self._tx(run)
        if got is None:
            return None
        if got[1]:
            self._drop_proofs(ref)
        return got[0]

    def public_rereview_failed(self, ref, now, version: int) -> str | None:
        """A re-review that failed (unreachable, or an answer that isn't one): the badge stays as it is and is tried
        again after REVIEW_RETRY_MINUTES, REVIEW_TRIES times in all under one rules version; the last failure keeps it
        as it is, marked reviewed under that version (and any RECHECKS code spent), so a re-review is tried a fixed
        number of times, never for ever. "kept" then, else None."""
        def run(db):
            row = db.execute("SELECT * FROM public_badges WHERE ref=? AND state='made'", (ref,)).fetchone()
            return "kept" if row is not None and _rereview_failed(db, row, now, version) else None
        return self._tx(run)

    def public_failed(self, ref, now) -> None:
        """A review that failed (the reviewer couldn't be reached, or its answer wasn't one): it stays in review and is
        tried again after REVIEW_RETRY_MINUTES."""
        self._tx(lambda db: db.execute("UPDATE public_badges SET review_failed_at=? WHERE ref=? AND state='reviewing'",
                                       (str(now), ref)))

    def public_remove(self, ref, now=None) -> bool:
        """Belong takes a made public badge away (the admin panel): it reads as removed, and its name can't be asked
        for again until Belong clears it. Every application of it closes ("removed", _app_closed: gone from its
        applicant's view at once), its holders' included, and any proof held for one is dropped."""
        day = _day(now) if now else datetime.utcnow().date().isoformat()

        def run(db):
            n = db.execute("UPDATE public_badges SET state='removed' WHERE ref=? AND state='made'", (ref,)).rowcount
            if n:
                for (key,) in db.execute("SELECT app_key FROM public_badge_apps WHERE ref=? AND state!='closed'",
                                         (ref,)).fetchall():
                    self._app_closed(db, ref, key, "removed", day)
            return n
        done = bool(self._tx(run, delete=True))
        if done:
            self._drop_proofs(ref)
        return done

    def public_clear(self, ref) -> bool:
        """Belong deletes a refused or removed proposal (and its asks), so its name can be asked for again."""
        done = bool(self._tx(lambda db: db.execute("DELETE FROM public_badges WHERE ref=? AND state IN ('refused', "
                                                   "'removed')", (ref,)).rowcount, delete=True))
        if done:
            self._drop_proofs(ref)
        return done

    def public_rows(self, limit: int = 200) -> list:
        """For Belong's admin panel: each proposal's ref, name, state, exact interest (the caller floors it), days,
        proof, severity and refusal code. Never who asked."""
        out = []
        for r in self._rows("SELECT * FROM public_badges ORDER BY state='reviewing' DESC, proposed_on DESC LIMIT ?",
                            (int(limit),)):
            out.append({"ref": r["ref"], "name": r["name"], "state": r["state"],
                        "asks": self._rows("SELECT COUNT(*) AS n FROM public_badge_asks WHERE ref=?",
                                           (r["ref"],))[0]["n"],
                        "proposed_on": r["proposed_on"], "made_on": r["made_on"],
                        "asked": {"kinds": [k for k in (r["asked_proof"] or "").split(",") if k in PROOF_KINDS],
                                  "lapses": bool(r["asked_lapses"])},
                        "proof": {"kinds": [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS],
                                  "lapses": bool(r["lapses"])} if r["state"] in ("made", "removed") else None,
                        "why": r["why"] if r["state"] == "refused" else None,
                        "severity": r["severity"] if r["state"] in ("made", "removed") and r["severity"] in SEVERITIES
                        else None,
                        "applications": self._app_counts(r["ref"])})
        return out

    def _app_counts(self, ref=None) -> dict:
        """Exact counts of applications by state (of one badge, or of all), for Belong's admin panel only (the caller
        floors them)."""
        rows = self._rows("SELECT state, COUNT(*) AS n FROM public_badge_apps " + ("WHERE ref=? " if ref else "") +
                          "GROUP BY state", (ref,) if ref else ())
        by = {r["state"]: r["n"] for r in rows}
        return {s: by.get(s, 0) for s in APP_STATES}

    def public_app_counts(self) -> dict:
        return self._app_counts()

    def public_counts(self) -> dict:
        """Exact counts of proposals by state, for Belong's admin panel only (the caller floors them)."""
        by = {r["state"]: r["n"] for r in self._rows("SELECT state, COUNT(*) AS n FROM public_badges GROUP BY state")}
        return {s: by.get(s, 0) for s in PUBLIC_STATES}

    # -- applying for a made public badge (the module docstring's "Applying") -----------------------------------------

    def _drop_proofs(self, ref) -> None:
        for k in [k for k in self._proofs if k[0] == ref]:
            self._proofs.pop(k, None)

    def held_proofs(self, now=None) -> list:
        """The (ref, app_key) of every proof held now, for the audit (leaks A30), with now how many hours each has been
        held: never the proof itself."""
        if now is None:
            return list(self._proofs)
        return [(k[0], k[1], round(_minutes_since(v.get("at"), now) / 60, 3)) for k, v in self._proofs.items()]

    def public_expire_proofs(self, now) -> list:
        """A proof held PROOF_HOLD_HOURS without a decision (the checker down or never answering): its
        application closes ("unchecked_proof") and the proof is dropped, so no proof is held longer than that. The
        (ref, app_key) of each closed."""
        old = [k for k, v in self._proofs.items() if _minutes_since(v.get("at"), now) >= PROOF_HOLD_HOURS * 60]
        if not old:
            return []
        day = _day(now)

        def run(db):
            return [k for k in old if db.execute("SELECT 1 FROM public_badge_apps WHERE ref=? AND app_key=? AND "
                                                 "state='checking'", k).fetchone()
                    and self._app_closed(db, k[0], k[1], "unchecked_proof", day, "agent")]
        closed = self._tx(run, delete=True)
        for k in old:
            self._proofs.pop(k, None)
        return closed

    def public_proof(self, account: str, ref, photo, mime, text, now, answers=None, id_photo=None, id_mime=None,
                     link=None, named: bool = False) -> str:
        """Their proof for their own application: the fixed rule first (proof_problem: an image of an allowed type and
        size, a short plain line of text and/or a link; for a questionnaire badge answers alone instead, answers_problem:
        one plain line for each of its questions), then the badge's own: a second photo (id_photo, an identity
        document's) only for a badge whose two document kinds are needed together (two_slots), and then different from
        the first; a link only for a badge proven by a code on a profile, to one of its sites (link_problem); and for a
        badge proven by its kinds together, every one of them (_covers). Only for an application waiting for proof (or
        one being checked whose proof was lost when the server restarted): sending is bounded by the application's own
        tries (RESEND_MOST) and by the proofs held at once (PROOFS_HELD_MAX), never by a count per account or per day.
        The proof is held in memory only (never in the store), with a random id of its own, until Belong's proof check
        decides; the application is then "checking". BadgeError with fixed words otherwise.
        named: whether the applicant's own ID check gives a verified name now (the caller reads it from the ID check:
        DemoSession._applicant_name). For a badge that takes an identity document it stands in for that document's photo
        (TRUST.md #165): no identity document's photo is taken (PROOF_PROBLEMS["id_known"]), the identity document counts
        as sent (_covers), and when an identity document alone is enough (its only kind, or any one kind enough) nothing
        more need be sent: the check then goes on that name alone. Where where its holder holds it matters (by_place),
        the place is said first, as for everyone."""
        has_answers = answers not in (None, [], ())
        has_id, has_link = id_photo not in (None, b""), link not in (None, "")
        if has_answers and (photo not in (None, b"") or text not in (None, "") or has_id or has_link):
            raise BadgeError(PROOF_PROBLEMS["not_answers"])
        problem = None if has_answers else proof_problem(photo, mime, text, id_photo, id_mime, link)
        nothing = problem == "none" and named is True  # the ID check's name alone, if the badge allows it (below)
        if problem and not nothing:
            raise BadgeError(PROOF_PROBLEMS[problem])
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise BadgeError(NO_APPLICATION)
        key = self.asker_key(ref, account)
        if len(self._proofs) >= PROOFS_HELD_MAX and (ref, key) not in self._proofs:
            raise BadgeError(PROOF_BUSY)

        def run(db):
            app = db.execute("SELECT a.state, a.code_salt, a.place_country, a.place_region, a.place_at, b.proof, "
                             "b.questions, b.together, b.sites, b.setup, b.by_place FROM public_badge_apps a JOIN "
                             "public_badges b USING(ref) WHERE a.ref=? AND a.app_key=? AND b.state='made'",
                             (ref, key)).fetchone()
            if app is None or not (app["state"] == "proof" or (app["state"] == "checking" and
                                                               (ref, key) not in self._proofs)):
                raise BadgeError(NO_APPLICATION)
            kinds = [k for k in (app["proof"] or "").split(",") if k in PROOF_KINDS]
            by_id_check = named is True and ID_DOC in kinds
            if nothing and not (by_id_check and (not app["together"] or kinds == [ID_DOC])):
                raise BadgeError(PROOF_PROBLEMS["none"])
            if QUESTIONS not in kinds and app["setup"] == "done" and app["by_place"] == 1:
                # where they hold it is said first, on the server as on the card, only where that matters
                c = place_country(app["place_country"])
                if c is None:
                    raise BadgeError(PLACE_PROBLEMS["first"])
                state = self._app_place(db, ref, c, app["place_region"], app["place_at"], now)[0]
                if state == "region":
                    raise BadgeError(PLACE_PROBLEMS["region"])
                if state == "no":
                    raise BadgeError(PLACE_PROBLEMS["not_granted"])  # never from a place where it isn't granted
            together = bool(app["together"])
            if QUESTIONS in kinds:
                qs = stored_questions(app["questions"])
                if qs is None:
                    raise BadgeError(QUESTIONS_NONE)
                if not has_answers:
                    raise BadgeError(PROOF_PROBLEMS["not_answers"])
                if answers_problem(answers, len(qs)):
                    raise BadgeError(PROOF_PROBLEMS["answers"])
            elif has_answers:
                raise BadgeError(PROOF_PROBLEMS["not_questions"])
            else:
                if by_id_check and (has_id or (photo not in (None, b"") and ISSUER_DOC not in kinds)):
                    raise BadgeError(PROOF_PROBLEMS["id_known"])  # their ID check stands in for it: never its photo
                if has_id and not two_slots(kinds, together):
                    raise BadgeError(PROOF_PROBLEMS["id_photo"])
                if has_link:
                    if PROFILE_CODE not in kinds:
                        raise BadgeError(PROOF_PROBLEMS["not_link"])
                    sites = stored_sites(app["sites"])
                    if sites is None:
                        raise BadgeError(PROOF_PROBLEMS["no_sites"])
                    if link_problem(link, sites):
                        raise BadgeError(PROOF_PROBLEMS["link"])
                    if not app["code_salt"]:  # no code shown yet: one is made now, so the card shows it
                        db.execute("UPDATE public_badge_apps SET code_salt=? WHERE ref=? AND app_key=?",
                                   (secrets.token_hex(16), ref, key))
                if not _covers(kinds, together, {"photo": photo, "id_photo": id_photo, "text": text, "link": link},
                               by_id_check):
                    raise BadgeError(PROOF_PROBLEMS["two_photos" if two_slots(kinds, together) and not by_id_check
                                                    and not (photo and has_id) else "together"])
                if two_slots(kinds, together) and has_id and photo not in (None, b"") and bytes(photo) == bytes(id_photo):
                    raise BadgeError(PROOF_PROBLEMS["two_photos"])
            db.execute("UPDATE public_badge_apps SET state='checking', tries=0, failed_at=NULL, again=NULL, again_part=NULL, "
                       "short=NULL, "
                       "missing=NULL WHERE ref=? AND app_key=?", (ref, key))
        self._tx(run)
        self._proofs[(ref, key)] = {"id": secrets.token_hex(8), "photo": bytes(photo) if photo else None,
                                    "mime": mime if photo else None,
                                    "id_photo": bytes(id_photo) if has_id else None,
                                    "id_mime": id_mime if has_id else None,
                                    "text": " ".join(text.split()) if isinstance(text, str) and text.strip() else None,
                                    "answers": tuple(" ".join(a.split()) for a in answers) if has_answers else None,
                                    "link": link if has_link else None, "code_seen": False,
                                    "named": named is True and not has_answers, "at": str(now)}
        return "checking"

    def public_proof_back(self, ref, key, proof_id) -> bool:
        """A held proof sent while the applicant's own ID check stood in for an identity document's photo, whose ID check
        gives no name any more: the application goes back to waiting for proof and that proof is dropped (check_open's
        rule: only that very proof), so its card asks for the photo as everyone else's does. Whether it went back."""
        def run(db):
            row = db.execute("SELECT a.state FROM public_badge_apps a JOIN public_badges b USING(ref) WHERE a.ref=? AND "
                             "a.app_key=? AND b.state='made'", (ref, key)).fetchone()
            if not check_open(row, self._proofs.get((ref, key)), proof_id):
                return False
            db.execute("UPDATE public_badge_apps SET state='proof', tries=0, failed_at=NULL WHERE ref=? AND app_key=? "
                       "AND state='checking'", (ref, key))
            return True
        back = self._tx(run)
        if back:
            self._proofs.pop((ref, key), None)
        return back

    def public_page_checked(self, ref, key, proof_id, page) -> str | None:
        """The page a held proof's link opened (proof_fetch.py, its text): when the application's own one-time code is
        in it (code_on_page, by code alone) and the link itself doesn't carry it (link_carries_code: a page repeating
        its own address proves nothing), that page as the proof check is sent it (mark_code: the code replaced by
        PROFILE_CODE_MARK); otherwise None. Whether it was found is noted on the proof held for that very proof
        (check_open's rule), so a grant on a link never comes without it (public_check_decide). The code is made here
        from the application's salt and never leaves this book."""
        def run(db):
            row = db.execute("SELECT a.state, a.code_salt FROM public_badge_apps a JOIN public_badges b USING(ref) "
                             "WHERE a.ref=? AND a.app_key=? AND b.state='made'", (ref, key)).fetchone()
            held = self._proofs.get((ref, key))
            if not check_open(row, held, proof_id) or not held.get("link"):
                return False
            code = profile_code(self._key, ref, key, row["code_salt"])
            found = code_on_page(code, page) and not link_carries_code(held["link"], code)
            held["code_seen"] = found
            return mark_code(code, page) if found else None
        return self._tx(run)

    def public_checks_pending(self, now, limit=3) -> list:
        """Applications being checked whose proof is held, due again by CHECK_BACKOFF_MINUTES if a check failed, at most
        limit (None: all; no daily cap): [{ref, key, proof_id, name, kinds, together, lapses,
        severity, photo, mime, id_photo, id_mime, text, link, sites, answers, questions, checklist, where}] (never
        a country: the check reads it from the ID check when it runs, DemoSession._applicant_country), with place, where
        they hold it and what its research found there (public_place_of, or None); one whose place's research isn't
        done yet waits for it, and one whose place turned out not to grant it or to need a region goes back to waiting
        for proof, its proof dropped, so the card asks again (public_place_gate). One being
        checked whose proof is no longer held (the server restarted) goes back to waiting for proof; a proof held for an
        application no longer being checked is dropped."""
        left = float("inf") if limit is None else max(0, limit)
        rows = self._rows("SELECT a.ref, a.app_key, a.failed_at, a.tries, b.name, b.proof, b.lapses, b.questions, "
                          "b.severity, b.checklist, b.where_list, b.together, b.sites FROM "
                          "public_badge_apps a JOIN "
                          "public_badges b USING(ref) WHERE a.state='checking' AND b.state='made' ORDER BY a.started_on, "
                          "a.ref")
        checking = {(r["ref"], r["app_key"]) for r in rows}
        for k in [k for k in self._proofs if k not in checking]:
            self._proofs.pop(k, None)
        lost = [k for k in checking if k not in self._proofs]
        if lost:
            self._tx(lambda db: [db.execute("UPDATE public_badge_apps SET state='proof' WHERE ref=? AND app_key=? AND "
                                            "state='checking'", k) for k in lost])
        out, back = [], []
        for r in rows:
            held = self._proofs.get((r["ref"], r["app_key"]))
            if held is None or len(out) >= left:
                continue
            if not backoff_due(r["failed_at"], r["tries"], now):
                continue
            gate = self.public_place_gate(r["ref"], r["app_key"], now)
            if gate == "wait":
                continue  # what proves it where they hold it is being looked up: checked against that once it is
            if gate == "back":  # their place turned out not to grant it, or to need a region: the card asks again
                back.append((r["ref"], r["app_key"]))
                continue
            out.append({"ref": r["ref"], "key": r["app_key"], "proof_id": held["id"], "name": r["name"],
                        "kinds": [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS],
                        "together": bool(r["together"]),
                        "lapses": bool(r["lapses"]), "severity": r["severity"] if r["severity"] in SEVERITIES else None,
                        "photo": held["photo"], "mime": held["mime"],
                        "id_photo": held.get("id_photo"), "id_mime": held.get("id_mime"),
                        "text": held["text"], "link": held.get("link"), "sites": stored_sites(r["sites"]) or [],
                        "named": held.get("named") is True,
                        "answers": held.get("answers"),
                        "questions": stored_questions(r["questions"]),
                        "checklist": stored_checklist(r["checklist"]) or [],
                        "place": self.public_place_of(r["ref"], r["app_key"]),
                        "where": stored_where(r["where_list"]) or []})
        if back:
            for k in back:
                self._proofs.pop(k, None)  # never checked against words that aren't where they hold it
            self._tx(lambda db: [db.execute("UPDATE public_badge_apps SET state='proof', tries=0, failed_at=NULL, "
                                            "again=NULL, again_part=NULL, short=NULL, missing=NULL WHERE ref=? AND "
                                            "app_key=? AND "
                                            "state='checking'", k) for k in back])
        return out

    def public_setups_pending(self, now, limit: int = 3) -> list:
        """Made badges whose setup (what to send: proof_check.setup_request) hasn't run yet, that have a severity and
        aren't waiting to go back to Belong's review, due again by CHECK_BACKOFF_MINUTES if one failed, at most limit:
        [{ref, name, kinds, severity, together}]. Nothing about anyone."""
        # a badge left with none for good is tried again, a fresh SETUP_TRIES, once SETUP_RETRY_HOURS have passed since
        # (its card keeps what it says meanwhile), so fixed words never stay on its card for long
        stale = [r["ref"] for r in self._rows("SELECT ref, setup_failed_at FROM public_badges WHERE state='made' AND "
                                              "setup='failed' AND recheck IS NULL AND setup_failed_at IS NOT NULL")
                 if _minutes_since(r["setup_failed_at"], now) >= SETUP_RETRY_HOURS * 60]
        if stale:
            self._tx(lambda db: [db.execute("UPDATE public_badges SET setup=NULL, setup_tries=0, setup_failed_at=NULL "
                                            "WHERE ref=? AND setup='failed'", (ref,)) for ref in stale])
        out = []
        for r in self._rows("SELECT ref, name, proof, severity, together, setup_tries, setup_failed_at FROM public_badges WHERE "
                            "state='made' AND setup IS NULL AND recheck IS NULL ORDER BY made_on, ref"):
            if len(out) >= limit:
                break
            if r["severity"] not in SEVERITIES or not backoff_due(r["setup_failed_at"], r["setup_tries"], now):
                continue
            out.append({"ref": r["ref"], "name": r["name"], "severity": r["severity"], "together": bool(r["together"]),
                        "kinds": [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS]})
        return out

    def public_setup_done(self, ref, setup) -> bool:
        """A made badge's setup as the Warden let it through (Warden.exit_badge_setup: {"guide", "questions", "about",
        "checklist", "where", "sites", "by_place"}), written once for everyone under SETUP_RULES: whether what proves it
        depends on where its holder holds it (by_place: a bool, never on a questionnaire badge; when false, its
        applications drop any place they held and its places' research goes, as no place is asked for it), its line (a questionnaire badge's may be None:
        proof_line's fixed words show), a questionnaire badge's questions (QUESTIONS_MIN to QUESTIONS_MAX), the line
        saying what it means (or None) and, for any other badge, the checklist of what its proof must show (or None: the
        fixed words of its kinds show) and where its proof comes from in the main countries that grant it (stored_where's
        shape, or None or an empty list: none kept), and for a badge proven by a code on a public profile the sites where
        such a profile shows it (stored_sites' shape: required for that kind, never on another badge), never anything
        else. A badge set up again under newer rules keeps the questions
        it has, so answers on their way still answer them. Only for a badge still made. Whether it was written."""
        if not (isinstance(setup, dict) and set(setup) == {"guide", "questions", "about", "checklist", "where", "sites",
                                                           "by_place"}) or type(setup["by_place"]) is not bool:
            return False
        by_place = setup["by_place"]
        guide, qs, about, checklist = setup["guide"], setup["questions"], setup["about"], setup["checklist"]
        where, sites = setup["where"] or None, setup["sites"] or None
        if not (sites is None or stored_sites(json.dumps(sites)) is not None):
            return False
        if not (where is None or (qs is None and stored_where(json.dumps(where)) is not None)):
            return False
        if not (about is None or (isinstance(about, str) and 0 < len(about) <= ABOUT_MAX)):
            return False
        if not (checklist is None or (qs is None and stored_checklist(json.dumps(checklist)) is not None)):
            return False
        if not ((isinstance(guide, str) and 0 < len(guide) <= GUIDE_MAX) or (guide is None and qs is not None)):
            return False
        if qs is not None and not (isinstance(qs, list) and QUESTIONS_MIN <= len(qs) <= QUESTIONS_MAX
                                   and all(isinstance(q, str) and 0 < len(q) <= QUESTION_MAX for q in qs)):
            return False

        def run(db):
            row = db.execute("SELECT proof, questions, checklist FROM public_badges WHERE ref=? AND state='made' AND "
                             "setup IS NULL", (ref,)).fetchone()
            if row is None or (QUESTIONS in (row["proof"] or "").split(",")) != (qs is not None) \
                    or (PROFILE_CODE in (row["proof"] or "").split(",")) != (sites is not None) \
                    or (by_place and qs is not None):
                return 0
            if not by_place:  # no place is asked for it: its applications drop any place they held, and its research
                db.execute("UPDATE public_badge_apps SET place_country=NULL, place_region=NULL, place_at=NULL, "
                           "place_moves=NULL WHERE ref=?", (ref,))
                db.execute("DELETE FROM public_badge_places WHERE ref=?", (ref,))
            kept = stored_questions(row["questions"]) if qs is not None else None
            if stored_checklist(row["checklist"]) != checklist:  # what a refusal didn't show named the old items
                db.execute("UPDATE public_badge_apps SET missing=NULL WHERE ref=?", (ref,))
            return db.execute("UPDATE public_badges SET setup='done', setup_rules=?, guide=?, questions=?, about=?, "
                              "checklist=?, where_list=?, sites=?, by_place=? WHERE ref=?",
                              (SETUP_RULES, guide, json.dumps(kept or qs) if qs is not None else None, about,
                               json.dumps(checklist) if checklist is not None else None,
                               json.dumps(where, ensure_ascii=False) if where is not None else None,
                               json.dumps(sites) if sites is not None else None, int(by_place), ref)).rowcount
        return bool(self._tx(run))

    # -- where an applicant holds a badge, and what proves it there (SPEC §2, "Public badges"; TRUST.md #159) ----------

    @staticmethod
    def _by_place(db, ref) -> bool:
        """Whether applicants of this badge are asked where they hold it: its setup is done under these rules and says
        what proves it depends on where its holder holds it (by_place, the setup AI's judgment for that badge). A badge
        not set up yet, or set up to say it doesn't, asks no place: no place is researched, required or used."""
        row = db.execute("SELECT setup, by_place FROM public_badges WHERE ref=? AND state='made'", (ref,)).fetchone()
        return row is not None and row["setup"] == "done" and row["by_place"] == 1

    @staticmethod
    def _place_row(db, ref, country, region):
        """The research of one badge in one place under SETUP_RULES (region "" for the country itself), or None."""
        if country is None:
            return None
        row = db.execute("SELECT * FROM public_badge_places WHERE ref=? AND country=? AND region=? AND rules=?",
                         (ref, country, region or "", SETUP_RULES)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _place_view(crow, rrow, region):
        """What one application's place stands at, from its country's research (crow) and its region's (rrow): (state,
        regions, done row). state: "looking" (no research yet), "done", "no" (not granted there), "anywhere" (not tied
        to any country: the badge's own words show), "failed" (research left
        for good: the badge's own words show), or "region" (the country grants it region by region and no region of its
        list is picked yet: regions is that list)."""
        if crow is None or crow["state"] is None:
            return "looking", None, None
        if crow["state"] == "regional":
            regions = stored_list(crow["regions"], REGIONS_MIN, REGIONS_MAX, REGION_MAX)
            if regions is None:
                return "failed", None, None
            if not region_listed(regions, region):
                return "region", regions, None
            if rrow is None or rrow["state"] is None:
                return "looking", None, None
            crow = rrow
        if crow["state"] == "done":
            return "done", None, crow
        return (crow["state"] if crow["state"] in ("no", "anywhere") else "failed"), None, None

    def public_place_of(self, ref, key) -> dict | None:
        """Where one application's applicant holds the badge and what its research found there, for that application's
        own check only (proof_check.examine_place): {"country", "region", "guide", "checklist", "documents", "register"}
        once that place's research is done, else None."""
        def run(db):
            app = db.execute("SELECT place_country, place_region FROM public_badge_apps WHERE ref=? AND app_key=?",
                             (ref, key)).fetchone()
            if app is None or place_country(app["place_country"]) is None or not self._by_place(db, ref):
                return None
            c, r = app["place_country"], app["place_region"]
            state, _, done = self._place_view(self._place_row(db, ref, c, None),
                                              self._place_row(db, ref, c, r) if r else None, r)
            if state != "done":
                return None
            items = stored_checklist(done["checklist"])
            docs = stored_list(done["documents"], DOCUMENTS_MIN, DOCUMENTS_MAX, DOCUMENT_MAX)
            guide = done["guide"] if isinstance(done["guide"], str) and 0 < len(done["guide"]) <= GUIDE_MAX else None
            if items is None or docs is None or guide is None:
                return None
            register = done["register"] if isinstance(done["register"], str) and done["register"] else None
            return {"country": c, "region": r or None, "guide": guide, "checklist": items, "documents": docs,
                    "register": register}
        with self.store._lock:
            return run(self.store._db)

    def _app_place(self, db, ref, country, region, at, now):
        """One application's place as its applicant may see it and act on it: what its research says now (_place_view),
        shown the moment it is done (the owner's choice: no wait)."""
        return self._place_view(self._place_row(db, ref, country, None),
                                self._place_row(db, ref, country, region) if region else None, region)

    def public_place_gate(self, ref, key, now) -> str:
        """Whether one application being checked may be checked now: "go" (no place, from before places were asked,
        a badge that asks no place (_by_place), or its research done, left or not tied to a country), "wait" (its research not done yet) or "back" (it isn't granted there, or a region is to
        be picked: it goes back to waiting for proof and the card asks)."""
        with self.store._lock:
            db = self.store._db
            app = db.execute("SELECT place_country, place_region, place_at FROM public_badge_apps WHERE ref=? AND "
                             "app_key=?", (ref, key)).fetchone()
            c = place_country(app["place_country"]) if app is not None else None
            if c is None or not self._by_place(db, ref):
                return "go"  # no place, or none asked for this badge: checked against the badge's own words
            r = app["place_region"]
            state = self._place_view(self._place_row(db, ref, c, None), self._place_row(db, ref, c, r) if r else None,
                                     r)[0]
            if state == "looking":
                return "wait"
            if state in ("no", "region"):
                return "back"
            return "go"

    def public_set_place(self, account: str, ref, country, region=None, now=None) -> str:
        """Where they hold the badge, for their own application waiting for proof of a badge proven by anything but
        answers whose setup says what proves it depends on where it is held (_by_place; otherwise PLACE_PROBLEMS["none"]):
        a country the published world list knows (place_country) and, only once that country's own research
        says it is granted region by region and they have seen its list (their own country's view is "region", or a
        region of it is picked already), a region from the names it gave (region_problem's shape, and one of them).
        A new country drops the region. A change of place drops why
        the last proof was sent back and what it didn't show (judged against the old place's checklist); at most
        PLACE_CHANGES_PER_DAY changes a day for one application (PLACE_PROBLEMS["changes"]). The same method the card's
        tap and their own agent call. "proof", or BadgeError with fixed words. Never a receipt: it is theirs alone,
        shown to no one else."""
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise BadgeError(NO_APPLICATION)
        code = place_country(country)
        if code is None:
            raise BadgeError(PLACE_PROBLEMS["country"])
        if region is not None and region_problem(region):
            raise BadgeError(PLACE_PROBLEMS["region"])
        key = self.asker_key(ref, account)
        now = now if now is not None else _now()

        def run(db):
            app = db.execute("SELECT a.state, a.place_country, a.place_region, a.place_at, a.place_moves, b.proof FROM "
                             "public_badge_apps a JOIN public_badges b USING(ref) WHERE a.ref=? AND a.app_key=? AND "
                             "b.state='made'", (ref, key)).fetchone()
            if app is None or app["state"] != "proof":
                raise BadgeError(NO_APPLICATION)
            if QUESTIONS in (app["proof"] or "").split(",") or not self._by_place(db, ref):
                raise BadgeError(PLACE_PROBLEMS["none"])  # only where what proves it depends on the place
            if region is not None:
                crow = self._place_row(db, ref, code, None)
                regions = stored_list(crow["regions"], REGIONS_MIN, REGIONS_MAX, REGION_MAX) \
                    if crow is not None and crow["state"] == "regional" else None
                seen = app["place_country"] == code and (
                    app["place_region"] is not None
                    or self._app_place(db, ref, code, None, app["place_at"], now)[0] == "region")
                if not seen or not region_listed(regions, region):
                    raise BadgeError(PLACE_PROBLEMS["region"])
            if (app["place_country"], app["place_region"]) == (code, region):
                return "proof"  # the same place again: nothing changes
            day, moves = _day(now), str(app["place_moves"] or "")
            n = int(moves.split("|")[1]) if moves.startswith(day + "|") and moves.split("|")[1].isdigit() else 0
            if n >= PLACE_CHANGES_PER_DAY:
                raise BadgeError(PLACE_PROBLEMS["changes"])
            db.execute("UPDATE public_badge_apps SET place_country=?, place_region=?, place_at=?, place_moves=?, "
                       "missing=NULL, again_part=CASE WHEN again='not_shown' THEN NULL ELSE again_part END, "
                       "again=CASE WHEN again='not_shown' THEN NULL ELSE again END WHERE ref=? AND "
                       "app_key=?", (code, region, str(now), f"{day}|{n + 1}", ref, key))
            return "proof"
        return self._tx(run)

    def public_places_pending(self, now, limit: int = 3) -> list:
        """Places whose research hasn't run yet under SETUP_RULES, asked for by an application waiting for proof or
        being checked of a badge whose setup says what proves it depends on where it is held (_by_place), due again by CHECK_BACKOFF_MINUTES if one failed, at most limit: [{ref, name, kinds, country,
        region}], a country first and a region of it only once that country's research says it is granted region by
        region. Research under older rules is dropped first, and a place left with the badge's own words ("failed") is
        researched afresh, a new PLACE_TRIES, once PLACE_RETRY_HOURS have passed since its last try. Nothing about
        anyone: the same place asked by many is one."""
        if self._rows("SELECT 1 FROM public_badge_places WHERE rules != ? LIMIT 1", (SETUP_RULES,)):
            self._tx(lambda db: db.execute("DELETE FROM public_badge_places WHERE rules != ?", (SETUP_RULES,)))
        stale = [(r["ref"], r["country"], r["region"]) for r in self._rows(
            "SELECT ref, country, region, failed_at FROM public_badge_places WHERE state='failed' AND failed_at IS NOT "
            "NULL") if _minutes_since(r["failed_at"], now) >= PLACE_RETRY_HOURS * 60]
        if stale:
            self._tx(lambda db: [db.execute("UPDATE public_badge_places SET state=NULL, tries=0, failed_at=NULL WHERE "
                                            "ref=? AND country=? AND region=? AND state='failed'", k) for k in stale])
        out, seen = [], set()
        rows = self._rows("SELECT DISTINCT a.ref, a.place_country, a.place_region, b.name, b.proof FROM "
                          "public_badge_apps a JOIN public_badges b USING(ref) WHERE a.state IN ('proof', 'checking') "
                          "AND b.state='made' AND a.place_country IS NOT NULL ORDER BY a.started_on, a.ref")
        with self.store._lock:
            db = self.store._db
            for r in rows:
                kinds = [k for k in (r["proof"] or "").split(",") if k in PROOF_KINDS]
                c = place_country(r["place_country"])
                if c is None or QUESTIONS in kinds or len(out) >= limit or not self._by_place(db, r["ref"]):
                    continue
                crow = self._place_row(db, r["ref"], c, None)
                want = None
                if crow is None or crow["state"] is None:
                    want = (c, None, crow)
                elif crow["state"] == "regional" and r["place_region"]:
                    regions = stored_list(crow["regions"], REGIONS_MIN, REGIONS_MAX, REGION_MAX) or []
                    rrow = self._place_row(db, r["ref"], c, r["place_region"])
                    if region_listed(regions, r["place_region"]) and (rrow is None or rrow["state"] is None):
                        want = (c, r["place_region"], rrow)
                if want is None or (r["ref"], want[0], want[1]) in seen:
                    continue
                if want[2] is not None and not backoff_due(want[2]["failed_at"], want[2]["tries"], now):
                    continue
                seen.add((r["ref"], want[0], want[1]))
                out.append({"ref": r["ref"], "name": r["name"], "kinds": kinds, "country": want[0], "region": want[1]})
        return out

    def public_place_done(self, ref, country, region, got) -> bool:
        """One place's research as the Warden let it through (Warden.exit_place_research): ("no", None), ("anywhere",
        None), ("regional",
        region names) for a country alone, or ("done", {"guide", "checklist", "documents", "register"}), written once
        under SETUP_RULES for everyone in that place, never anything else. Only for a badge still made and a place not
        yet researched. Whether it was written."""
        if place_country(country) is None or not (region is None or not region_problem(region)) \
                or not (isinstance(got, tuple) and len(got) == 2 and got[0] in ("no", "anywhere", "regional", "done")):
            return False
        state, body = got
        regions = guide = items = docs = register = None
        if state == "regional":
            if region is not None or stored_list(json.dumps(body), REGIONS_MIN, REGIONS_MAX, REGION_MAX) is None \
                    or any(region_problem(n) for n in body):
                return False
            regions = json.dumps(body, ensure_ascii=False)
        elif state == "done":
            if not (isinstance(body, dict) and set(body) == {"guide", "checklist", "documents", "register"}):
                return False
            guide, register = body["guide"], body["register"]
            items = json.dumps(body["checklist"], ensure_ascii=False)
            docs = json.dumps(body["documents"], ensure_ascii=False)
            if not (isinstance(guide, str) and 0 < len(guide) <= GUIDE_MAX) or stored_checklist(items) is None \
                    or stored_list(docs, DOCUMENTS_MIN, DOCUMENTS_MAX, DOCUMENT_MAX) is None \
                    or not (register is None or (isinstance(register, str) and 0 < len(register) <= REGISTER_MAX)):
                return False
        elif body is not None:
            return False

        def run(db):
            made = db.execute("SELECT 1 FROM public_badges WHERE ref=? AND state='made'", (ref,)).fetchone()
            row = self._place_row(db, ref, country, region)
            if made is None or (row is not None and row["state"] is not None):
                return 0
            return db.execute("INSERT OR REPLACE INTO public_badge_places(ref, country, region, rules, state, tries, "
                              "failed_at, regions, guide, checklist, documents, register) VALUES (?, ?, ?, ?, ?, ?, "
                              "NULL, ?, ?, ?, ?, ?)",
                              (ref, country, region or "", SETUP_RULES, state, row["tries"] if row else 0, regions,
                               guide, items, docs, register)).rowcount
        return bool(self._tx(run))

    def public_place_failed(self, ref, country, region, now, final: bool = False) -> str | None:
        """One place's research that gave nothing usable: tried again by CHECK_BACKOFF_MINUTES, PLACE_TRIES times in
        all; the last (or final: the research answered that it couldn't find how it is granted there) leaves that place
        with the badge's own words ("failed") under these rules. Its state, or None."""
        if place_country(country) is None:
            return None

        def run(db):
            row = self._place_row(db, ref, country, region)
            if row is not None and row["state"] is not None:
                return None
            tries = (row["tries"] if row else 0) + 1
            state = "failed" if final or tries >= PLACE_TRIES else None
            db.execute("INSERT OR REPLACE INTO public_badge_places(ref, country, region, rules, state, tries, failed_at) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (ref, country, region or "", SETUP_RULES, state, tries, str(now)))
            return state
        return self._tx(run)

    def public_setup_failed(self, ref, now, final: bool = False) -> str | None:
        """A setup that gave nothing usable (nothing readable, or nothing the Warden's check let through): tried again
        by CHECK_BACKOFF_MINUTES, SETUP_TRIES times in all; the last try (or final) leaves the badge with none for good
        ("failed": proof_line's fixed words, and a questionnaire badge's applications say QUESTIONS_NONE; a badge set up
        again under newer rules keeps what it said before, which passed the Warden then). Its setup state, or None."""
        def run(db):
            row = db.execute("SELECT setup_tries FROM public_badges WHERE ref=? AND state='made' AND setup IS NULL",
                             (ref,)).fetchone()
            if row is None:
                return None
            tries = int(row["setup_tries"] or 0) + 1
            if final or tries >= SETUP_TRIES:  # when it failed, so it is tried again after SETUP_RETRY_HOURS
                db.execute("UPDATE public_badges SET setup='failed', setup_rules=?, setup_tries=?, setup_failed_at=? "
                           "WHERE ref=?", (SETUP_RULES, tries, str(now), ref))
                return "failed"
            db.execute("UPDATE public_badges SET setup_tries=?, setup_failed_at=? WHERE ref=?", (tries, str(now), ref))
            return None
        return self._tx(run)

    def public_check_decide(self, ref, key, proof_id, verdict, now, part=None):
        """Belong's proof check decided one application (its verdict as proof_check.read_verdict read it): ("approve",
        the day the proof runs out or None) or ("refuse", a CHECK_REFUSALS code), answers sent back ("refuse",
        ANSWERS_SHORT, one SHORT_CODES code or None per question: proof_check.read_answers), or its country step closed
        it ("refuse", COUNTRY_REFUSAL: proof_check.read_country), or code found what no AI may judge ("refuse", one of
        CODE_REFUSALS: two photos' names that don't match, a profile page that couldn't be opened or doesn't show the
        applicant's code). Taken only for an application still
        being checked with that very proof held (check_open): a verdict for another application, or for a proof since
        replaced, changes nothing. Approved, they hold the badge, until min(the proof's day, a year) when the badge
        lapses; a proof whose day has passed is refused as expired. A refusal for a RESEND code sends the application
        back to waiting for proof with that code (again), unless it is its RESEND_MOST-th such refusal, which closes it;
        any other refusal closes it. A refusal for a MISFIT code marks the application (misfit), so proofs that keep not
        fitting the badge across applicants send it back to Belong's review (public_misfits). The proof is dropped every
        time. A holding records how it was proven (proven_kinds, proven_severity, proven_together: the badge's kinds,
        severity and whether together, now). Whatever the check said, a badge proven by its kinds together is never
        granted for a proof held without every one of them (_covers; refused as not_shown, sent back for them), and a
        proof held with a link never without its code found on that page (public_page_checked; refused as CODE_MISSING).
        A proof that didn't show it may come with which items of the badge's checklist it failed ("refuse", "not_shown",
        their numbers: proof_check.read_verdict), kept on the application (missing) while it waits for proof again, so
        its card says them in the badge's own checked words (missing_lines).
        part: which part of what was sent the check's refusal is about (PROOF_PARTS: proof_check.verdict_part), or
        None; anything else is no decision. Kept on the application (again_part) only when it goes back to waiting for
        proof for the check's own code, one of PART_CODES, and the badge's kinds can take it (part_fits), so its card and
        its agent say it in fixed words (again_words); a refusal code itself gave (an approval that hadn't every kind or
        had run out, a page without their code) never keeps one.
        Returns "held", "proof", "closed", or None if nothing changed."""
        if part is not None and part not in PROOF_PARTS:
            return None
        short = missing = None
        if isinstance(verdict, tuple) and len(verdict) == 3 and verdict[:2] == ("refuse", ANSWERS_SHORT):
            short = list(verdict[2]) if isinstance(verdict[2], (list, tuple)) else None
            if short is None or stored_short(json.dumps(short)) is None:
                return None
            verdict = verdict[:2]
        elif isinstance(verdict, tuple) and len(verdict) == 3 and verdict[:2] == ("refuse", "not_shown"):
            missing = list(verdict[2]) if isinstance(verdict[2], (list, tuple)) else None
            if missing is None or stored_missing(json.dumps(missing)) is None:
                return None
            verdict = verdict[:2]
        if not isinstance(verdict, tuple) or len(verdict) != 2:
            return None
        if verdict[0] == "approve":
            if not (verdict[1] is None or (isinstance(verdict[1], str) and _DAY.fullmatch(verdict[1]))):
                return None
        elif not (verdict[0] == "refuse" and (verdict[1] in CHECK_REFUSALS or verdict[1] == COUNTRY_REFUSAL
                                              or verdict[1] in CODE_REFUSALS
                                              or (verdict[1] == ANSWERS_SHORT and short is not None))):
            return None
        day = _day(now)

        def run(db):
            row = db.execute("SELECT a.state, a.wrong, b.lapses, b.questions, b.proof, b.severity, b.checklist, "
                             "b.together FROM "
                             "public_badge_apps a JOIN public_badges b USING(ref) WHERE a.ref=? AND a.app_key=? AND "
                             "b.state='made'", (ref, key)).fetchone()
            if not check_open(row, self._proofs.get((ref, key)), proof_id):
                return None
            items = len(stored_checklist(row["checklist"]) or ())
            kept_missing = json.dumps(sorted(missing)) if missing and stored_missing(json.dumps(missing), items) else None
            said_code = verdict[1] if verdict[0] == "refuse" and verdict[1] in PART_CODES else None
            kept_part = part if said_code is not None and part_fits(part, [k for k in (row["proof"] or "").split(",")
                                                                          if k in PROOF_KINDS], bool(row["together"])) \
                else None
            if short is not None and len(short) != len(stored_questions(row["questions"]) or ()):
                return None  # codes for other questions than the badge's own: no decision

            def refuse(code):
                wrong = int(row["wrong"] or 0) + 1
                if code in MISFIT:
                    db.execute("UPDATE public_badge_apps SET misfit=1 WHERE ref=? AND app_key=?", (ref, key))
                if code in RESEND and wrong < RESEND_MOST:  # better proof may show it: they send again
                    db.execute("UPDATE public_badge_apps SET state='proof', again=?, again_part=?, short=?, missing=?, wrong=?, "
                               "tries=0, failed_at=NULL WHERE ref=? AND app_key=?",
                               (code, kept_part if code == said_code else None,
                                json.dumps(short) if code == ANSWERS_SHORT else None,
                                kept_missing if code == "not_shown" else None, wrong, ref, key))
                    return "proof"
                if code in RESEND:  # tries run out: say so, not the last proof's own reason
                    code = RESEND_SPENT
                db.execute("UPDATE public_badge_apps SET wrong=? WHERE ref=? AND app_key=?", (wrong, ref, key))
                self._app_closed(db, ref, key, code, day, "agent")
                return "closed"
            if verdict[0] == "approve":
                held = self._proofs.get((ref, key)) or {}
                kinds = [k for k in (row["proof"] or "").split(",") if k in PROOF_KINDS]
                # an identity document counts only by its photo, or by the ID check's name it was sent on (named: the
                # check never runs on it without that name, DemoSession._NameGone)
                if not _covers(kinds, bool(row["together"]), held, held.get("named") is True and ID_DOC in kinds):
                    return refuse("not_shown")  # never granted without every kind it takes together
                if held.get("link") and held.get("code_seen") is not True:
                    return refuse(CODE_MISSING)  # never granted on a page that didn't show their own code
                expires = verdict[1]
                if expires is not None and expires <= day:
                    return refuse("expired")
                until = None
                if row["lapses"]:
                    cap = (datetime.fromisoformat(day) + timedelta(days=HELD_DAYS)).date().isoformat()
                    until = min(expires, cap) if expires else cap
                together = bool(row["together"]) and len(kinds) >= 2
                db.execute("UPDATE public_badge_apps SET state='held', why=NULL, again=NULL, again_part=NULL, missing=NULL, "
                           "wrong=0, active=NULL, "
                           "decided_on=?, decided_by='agent', until=?, proven_kinds=?, proven_severity=?, "
                           "proven_together=? WHERE ref=? AND app_key=?",
                           (day, until, ",".join(kinds), row["severity"] if row["severity"] in SEVERITIES else None,
                            int(together), ref, key))
                return "held"
            return refuse(verdict[1])
        state = self._tx(run, delete=True)
        if state is not None:
            self._proofs.pop((ref, key), None)
        return state

    def public_check_failed(self, ref, key, proof_id, now):
        """A check that gave no verdict (the checker unreachable, or an answer that isn't one): the application stays
        being checked (its card says it is taking longer) and is tried again by CHECK_BACKOFF_MINUTES, CHECK_TRIES times
        in all; then it closes
        ("unchecked_proof") and the proof is dropped. Never a pass. Returns its state, or None if it wasn't open."""
        day = _day(now)

        def run(db):
            row = db.execute("SELECT a.state, a.tries FROM public_badge_apps a JOIN public_badges b USING(ref) WHERE "
                             "a.ref=? AND a.app_key=? AND b.state='made'", (ref, key)).fetchone()
            if not check_open(row, self._proofs.get((ref, key)), proof_id):
                return None
            if row["tries"] + 1 >= CHECK_TRIES:
                self._app_closed(db, ref, key, "unchecked_proof", day, "agent")
                return "closed"
            db.execute("UPDATE public_badge_apps SET tries=?, failed_at=? WHERE ref=? AND app_key=?",
                       (row["tries"] + 1, str(now), ref, key))
            return "checking"
        state = self._tx(run, delete=True)
        if state == "closed":
            self._proofs.pop((ref, key), None)
        return state

    def public_leave(self, account: str, ref, threshold: int | None = None) -> None:
        """They leave a public badge they hold, or withdraw an application of theirs at any time (its ask goes with it,
        and any proof held): deleted at once (overwritten). An application still waiting for its badge to open is their
        ask alone: withdrawn, it no longer counts as interest, and in the same transaction a proposal not yet reviewed
        that has no ask left goes too, and with the threshold one in review that no longer has enough waits again
        (forget_asker's rule). Asking again starts a new application. Nothing of theirs that is over can be left: it is
        no longer in their view, and what a fixed rule keeps of it (an ask Belong refused, so asking again gets the same
        answer; a closure that stands, APP_FINAL) stands until its own retention. BadgeError (LEAVE_NONE) if there is
        none."""
        if not isinstance(ref, str) or not _REF.fullmatch(ref):
            raise BadgeError(LEAVE_NONE)
        key = self.asker_key(ref, account)

        def run(db):
            if db.execute("SELECT 1 FROM public_badge_apps WHERE ref=? AND app_key=? AND state='closed'",
                          (ref, key)).fetchone():
                return 0  # closed: no longer theirs to leave, and what is kept of it stands until its retention
            n = db.execute("DELETE FROM public_badge_apps WHERE ref=? AND app_key=?", (ref, key)).rowcount
            if n:
                db.execute("DELETE FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, key))
                return n
            row = db.execute("SELECT state, reviewed_on FROM public_badges WHERE ref=?", (ref,)).fetchone()
            if row is None or not (row["state"] in ("waiting", "reviewing") and row["reviewed_on"] is None):
                return 0
            n = db.execute("DELETE FROM public_badge_asks WHERE ref=? AND asker_key=?", (ref, key)).rowcount
            if n:
                self._recheck_interest(db, threshold)
            return n
        if not self._tx(run, delete=True):
            raise BadgeError(LEAVE_NONE)
        self._proofs.pop((ref, key), None)

    def _recheck_interest(self, db, threshold) -> None:
        """Inside a transaction, after asks were taken back: every proposal not yet reviewed with no ask left is
        deleted (the name and proof its askers' agents chose go with it); with the threshold, one in review that no
        longer has enough asks waits again (public_reevaluate's rule)."""
        db.execute("DELETE FROM public_badges WHERE state IN ('waiting', 'reviewing') AND reviewed_on IS NULL AND "
                   "ref NOT IN (SELECT ref FROM public_badge_asks)")
        if threshold is not None:
            for (ref,) in db.execute("SELECT ref FROM public_badges WHERE state='reviewing' AND reviewed_on IS "
                                     "NULL").fetchall():
                if self._interest(db, ref) < threshold:
                    db.execute("UPDATE public_badges SET state='waiting' WHERE ref=?", (ref,))

    def public_app_keys(self, ref) -> list:
        """The keyed hashes of a badge's applications (for their receipts, under a hash of each): never an account."""
        return [r["app_key"] for r in self._rows("SELECT app_key FROM public_badge_apps WHERE ref=? ORDER BY app_key",
                                                 (ref,))]

    def forget_asker(self, account: str, threshold: int | None = None) -> int:
        """An account is deleted: its asks and applications of every public badge (and any proof held for one), gone at
        once (overwritten), and in the same
        transaction every proposal not yet reviewed that has no ask left (the name their agent chose and the proof it
        proposed go with it); with the threshold, one in review that no longer has enough asks waits again
        (public_reevaluate's rule). How many asks."""
        keys = [(r["ref"], self.asker_key(r["ref"], account)) for r in self._rows("SELECT ref FROM public_badges")]

        def run(db):
            n = sum(db.execute("DELETE FROM public_badge_asks WHERE ref=? AND asker_key=?", k).rowcount for k in keys)
            for k in keys:
                db.execute("DELETE FROM public_badge_apps WHERE ref=? AND app_key=?", k)
            self._recheck_interest(db, threshold)
            return n
        n = self._tx(run, delete=True)
        for k in keys:  # only once the rows are gone: never an application left being checked with no proof
            self._proofs.pop(k, None)
        for k in [k for k in self._closed if hmac.compare_digest(self.asker_key(k[0], account), str(k[1]))]:
            self._closed.pop(k, None)  # every note of theirs, a proposal since deleted included
        return n

    def _public_daily(self, db, today: str) -> None:
        """Part of the daily update: asks of a made or refused badge ASKS_KEPT_DAYS after the ask and the decision,
        and proposals not yet reviewed with no ask left, deleted. A proposal still waiting
        after PUBLIC_WAITING_DAYS closes for its askers ("not_opened", their own agent saying so once: _note_closed),
        its asks deleted at once (no rule needs them), and is deleted ASKS_KEPT_DAYS later."""
        old = _day_before(today, ASKS_KEPT_DAYS)
        db.execute("DELETE FROM public_badge_asks WHERE asked_on<? AND ref IN (SELECT ref FROM public_badges WHERE "
                   "state IN ('made', 'refused', 'removed') AND COALESCE(reviewed_on, '')<?)", (old, old))
        db.execute("DELETE FROM public_badges WHERE state='waiting' AND ref NOT IN (SELECT ref FROM public_badge_asks)")
        stale = [r["ref"] for r in db.execute("SELECT ref FROM public_badges WHERE state='waiting' AND proposed_on<?",
                                              (_day_before(today, PUBLIC_WAITING_DAYS),)).fetchall()]
        for ref in stale:
            for a in db.execute("SELECT asker_key, wording FROM public_badge_asks WHERE ref=?", (ref,)).fetchall():
                self._note_closed(ref, a["asker_key"], a["wording"], "not_opened")
            db.execute("UPDATE public_badges SET state='refused', why='not_opened', reviewed_on=?, reviewed_by='rules' "
                       "WHERE ref=?", (today, ref))
            db.execute("DELETE FROM public_badge_asks WHERE ref=?", (ref,))
        db.execute("DELETE FROM public_badges WHERE state='refused' AND why='not_opened' AND reviewed_on<?", (old,))
        db.execute("DELETE FROM public_badges WHERE state='reviewing' AND reviewed_on IS NULL AND ref NOT IN (SELECT ref "
                   "FROM public_badge_asks)")
        # Applications: a held badge that lapses runs out on its day (_app_closed: gone from its holder's view at once);
        # what a fixed rule keeps of a closed application is deleted APP_KEPT_DAYS after it closed.
        for ref, key in db.execute("SELECT ref, app_key FROM public_badge_apps WHERE state='held' AND until IS NOT NULL "
                                   "AND until<?", (today,)).fetchall():
            self._app_closed(db, ref, key, "lapsed", today)
        db.execute("DELETE FROM public_badge_apps WHERE state='closed' AND COALESCE(decided_on, started_on)<?",
                   (_day_before(today, APP_KEPT_DAYS),))


# -- public badges (SPEC §2, "Badges", "Public badges") ------------------------------------------------------------------

PUBLIC_BADGES_MAX = 3  # public badges a person has at once, counting every one not over (waiting, proof, checking, held
# and turned on); one held and turned off doesn't count, so a person may hold more than this
ACTIVE_MAX = 3  # held public badges turned on (shown on their profile) at once: the owner's number
ACTIVE_FULL = f"You can show {ACTIVE_MAX} badges at a time. Turn one off first."
ACTIVE_NONE = "There's no badge of yours to turn on or off."
ACTIVE_OFF = "Turned off: you keep it, but it isn't on your profile."  # an off holding's card, and a new grant held off
REVIEW_RETRY_MINUTES = 30  # a failed review is tried again after this
PUBLIC_NAME_WORDS = 5
PUBLIC_WAITING_DAYS = 180  # a proposal still waiting for interest is dropped after this
ASKS_KEPT_DAYS = NOTICE_DAYS  # asks of a made or refused badge are deleted after this
MADE_NAMES_MAX = 200  # made badges' names a person's agent is given at most
PUBLIC_STATES = ("waiting", "reviewing", "made", "refused", "removed")
PROOF_KINDS = ("identity_document", "email_code", "public_register", "issuer_confirms", "profile_code")
# Every public badge is verified (the owner's choice, 2026-12-01): answers to a few questions verify nothing, so they are
# no proof kind of a public badge, not alone and not as one of "any one of these". RETIRED_KINDS are kinds a public badge
# was once proven by: never in PROOF_KINDS, so no agent proposes one (public_proof_problem refuses it as UNVERIFIABLE), no
# review or staff approval gives one (_approval, badge_review.read_review), no setup writes questions, and a made badge
# still proven by one is closed when a book opens on its store (_unverified_removed), its applications and holdings
# closed with UNVERIFIABLE, said once to each. The questionnaire code that remains (stored_questions, answers_problem,
# ANSWERS_SHORT) is never reached by a badge's own kinds; anything ever offered again for a light interest will be
# something other than a badge.
QUESTIONS = "questions"
RETIRED_KINDS = (QUESTIONS,)
QUESTIONS_MIN, QUESTIONS_MAX = 1, 5
# How serious a badge is: one level Belong's review gives each badge when it makes it (badge_review.read_review), from how
# important the badge is and the harm someone falsely holding it could do. It is the only thing that sets how hard
# proving it is, through Belong's AI and never a table here: the review picks proof kinds to fit it, the setup step
# chooses how many questions and writes what to send knowing it, and the check judges proof and answers by it. The code
# fixes only these four values. It is Belong's own: shown to no one but Belong's admin panel (the owner's choice); a held
# badge says only how it was verified (proven_line).
SEVERITIES = ("light", "standard", "serious", "critical")
# Which proof shows a badge is Belong's review's judgment for that badge, case by case (badge_review.read_review), never a
# table here and never a floor keyed on its severity: the review chooses, from the kinds Belong can check now, the proof
# that is a good and trustworthy way to verify that very badge, alone or together, and whether all the kinds it chose
# are needed together (together: one proof made of all of them) or any one of them is enough. Code fixes only shapes:
# kinds only from PROOF_KINDS (never a retired one), together only with two or more kinds, and an application of a badge proven by its kinds together
# sends every one of them before it is checked (_covers) and is never granted without them.
ID_DOC, ISSUER_DOC = "identity_document", "issuer_confirms"
# A code on a public profile: Belong gives each application its own one-time code (profile_code: "belong-" and
# PROFILE_CODE_LENGTH letters and digits of base32, from a keyed hash of a random salt kept on the application, so the
# code itself is never stored and another applicant's page never shows yours), the person puts it on their own public
# profile on one of the sites the badge's setup names (SITES_MIN to SITES_MAX bare domain names: site_problem), and sends
# the https link (link_problem: on one of those sites exactly or its www. host, never a site of their own choosing nor
# a page someone made under a shared domain, and never a link that itself carries a code: link_carries_code). Belong
# opens that page (proof_fetch.py: public addresses only, a few redirects at most, each to an allowed site) and the check
# runs only when the code is in its text, found by code (code_on_page), never by the AI; the AI is then sent the page
# with the code replaced by PROFILE_CODE_MARK (mark_code), so it can judge whether the code sits in that profile's
# owner's own words and whether the profile, on that site, shows the badge. The link and the page go to Belong's proof check alone and are dropped at the
# decision, like any proof.
PROFILE_CODE = "profile_code"
PROFILE_CODE_PREFIX = "belong-"
PROFILE_CODE_LENGTH = 10  # 50 bits of base32
PROFILE_CODE_SHAPE = re.compile(r"belong-[a-z2-7]{10}")
PROFILE_CODE_MARK = "[[ONE-TIME CODE]]"  # where the code sat on a page, as the AI is sent it (never the code itself)
SITES_MIN, SITES_MAX = 1, 5
SITE_MAX = 100  # characters of one site's domain name
LINK_MAX = 300  # characters of the link to a profile
# Endings no public site has (special-use and private names): never a site a profile may be on.
SITE_NOT_PUBLIC = ("localhost", "local", "internal", "intranet", "private", "corp", "home", "lan", "test", "example",
                   "invalid", "onion", "arpa", "alt")
_SITE = re.compile(r"(?=.{4,100}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
PROVEN_KIND = {"identity_document": "an identity document", "email_code": "a code sent to an organization's mail",
               "public_register": "a public register", "issuer_confirms": "a letter, certificate or card from whoever "
               "grants it", "profile_code": "a code on a public profile"}
QUESTION_MAX = 160  # characters of one question
GUIDE_MAX = 160  # characters of the one line that says what proof to send
# What Belong's proof-check AI also writes once for each made badge at its setup, the same for everyone and nothing about
# anyone (proof_check.setup_request), each let through only by the Warden's fixed text rules (Warden.exit_badge_setup):
# one plain line saying what the badge means (about, shown in a held badge's note) and, for a badge proven by a document
# or a register, a short checklist of what its proof must show (CHECKLIST_MIN to CHECKLIST_MAX items), shown on its card
# before anything is sent and given to the check, which names the items a refused proof failed to show (MISSING). The
# only fixed parts are these bounds; what each item says is Belong's AI's, for that badge.
ABOUT_MAX = 120  # characters of the line that says what a badge means
CHECK_ITEM_MAX = 80  # characters of one item of what a badge's proof must show
CHECKLIST_MIN, CHECKLIST_MAX = 2, 5
# Where a badge's proof comes from: for a badge proven by a document or a register whose proper document and register
# differ between countries, the setup also writes, the same for everyone, a short list with one entry for each of the
# main countries that grant the status (WHERE_MIN to WHERE_MAX, the AI's choice from the research notes): the country as
# an ISO 3166-1 alpha-2 code and one plain phrase naming that country's proper document or register entry and who
# issues or keeps it (at most WHERE_ITEM_MAX characters). Empty when no one formally grants it or it is the same
# everywhere. The card lists it until the applicant says where they hold the badge (place_country below), then shows
# what proves it there instead. The examine step is given it too, to know which register a number is in.
WHERE_MIN, WHERE_MAX = 0, 8
WHERE_ITEM_MAX = 100  # characters of one country's phrase
# The setup rules' version: bumped whenever the setup step's prompt or what it writes changes, so every made badge set up
# (or left with fixed words) under an older one is set up again, once, by itself (BadgeBook._setups_renewed).
SETUP_RULES = 11  # 9: research notes without the web search's citations; proof researched for where it is held;
# 10: whether what proves a badge depends on where it is held (by_place), so a place is asked only where it matters
# 11: no questionnaire: every public badge is verified, so the setup never writes questions
# Where an applicant holds the badge (SPEC §2, "Public badges", "Where you hold it"; TRUST.md #159). An application
# waiting for proof of a badge proven by anything but answers carries its applicant's own place: a country (an ISO
# 3166-1 alpha-2 code the published world list knows: place_country) and, only where that country's own research says
# the status is granted region by region, a region picked from the names that research gave. Belong's AI researches
# each (badge, country[, region]) once, the same for everyone there (proof_check.place_request: the badge's name, its
# kinds, the country and the region, nothing else), and its card then shows that place's own line, checklist and
# documents. The code fixes only these shapes and counts; which documents, which regions and whether a country grants it
# by region are the AI's, per case. The place is the applicant's own: on their own card only.
REGIONS_MIN, REGIONS_MAX = 2, 80  # region names one country's research may give
REGION_MAX = 60  # characters of one region's name
_REGION = re.compile(r"[^\W\d_]+(?:(?:[ '’.-]|, )+[^\W\d_]+)*\.?")
DOCUMENTS_MIN, DOCUMENTS_MAX = 1, 4  # documents that prove a badge in one place
DOCUMENT_MAX = 100  # characters of one document's phrase
REGISTER_MAX = 120  # characters of the phrase naming the number or entry and the register it is in
PLACE_TRIES = 3  # place researches that give nothing usable before that place is left with the badge's own words
# A place left with the badge's own words ("failed") is researched afresh, a new PLACE_TRIES, once this long has passed
# since its last try, so a short outage never leaves everyone there on the badge's own words for good.
PLACE_RETRY_HOURS = 6
# A status that isn't tied to any country (one no country grants or keeps a register of, such as a status on a site or
# in a community) is "anywhere": the badge's own words show and it is never refused for the place. "no" is only for a
# status that some places grant and that place doesn't.
PLACE_STATES = ("done", "no", "regional", "anywhere", "failed")
# How often one application may change where it is held in a day: this bounds the place research one application can
# cause in a day (each new place at most one research). There is no Belong-wide daily cap on that research.
PLACE_CHANGES_PER_DAY = 6
PLACE_PROBLEMS = {"country": "Pick a country from the list.", "region": "Pick a region from the list.",
                  "none": "This badge doesn't ask where you hold it.",
                  "not_granted": "Belong found that this badge isn't granted there. Pick another place.",
                  "first": "Say where you hold it before you send proof.",
                  "changes": "You've changed where you hold it too often today. Try again tomorrow."}
ANSWER_MAX = 200  # characters of one answer
# Kinds a photo can show (an upload is offered only for these) and the kind a typed number shows.
PHOTO_KINDS = ("identity_document", "issuer_confirms")
NUMBER_KINDS = ("public_register",)
LINK_KINDS = (PROFILE_CODE,)  # the kind a link to a public profile shows
# What to send, in fixed words built from the badge's proof kinds, when its own line isn't there (no setup yet, or its
# line failed the Warden's check).
KIND_SEND = {"identity_document": "a clear photo of your passport, national identity card or driving license",
             "email_code": "a code sent to your organization's mail",
             "public_register": "your registration or license number as it appears on your license, so it can be checked with whoever issued it",
             "issuer_confirms": "a photo of the certificate, card or letter that grants it",
             "profile_code": "a code on your profile at a site that shows it"}
# The same words, short, for a badge with more kinds than KIND_SEND's words fit in one line (GUIDE_MAX): the fixed line
# names every kind's proof, never a generic "the proof this badge needs".
KIND_SEND_SHORT = {"identity_document": "a photo of your ID",
                   "email_code": "a code from your organization's mail",
                   "public_register": "your registration number",
                   "issuer_confirms": "a photo of the certificate or card",
                   "profile_code": "a code on your profile"}
QUESTIONS_SOON = "Belong is writing this badge's questions. Check back soon."
QUESTIONS_NONE = "Belong couldn't write questions for this badge."
SETUP_STATES = ("done", "failed")
SETUP_TRIES = 3  # setups that give nothing readable before a badge is left with none (its fixed words)
SETUP_RETRY_HOURS = 6  # a setup left with none for good is tried again, SETUP_TRIES times, after this
REVIEW_TRIES = 3  # re-reviews of a made badge that fail, or leave it with no severity, before it is kept as it is
# Proof kinds no review may choose and no agent propose yet: a code sent to an email address needs Belong to send that
# code, which it doesn't yet (an address alone never shows it is theirs), so a badge proven only by one could never be held.
PROOF_NOT_YET = ("email_code",)
# Why Belong can't offer a public badge, in fixed plain words that say why, each reading after "because" (the chat says
# "Belong can't offer that badge because <words>.") and after "Closed: " on its card. The fixed rule's come at once
# (RULE_CODES); the rest from Belong's review (badge_review.REVIEW_CODES), or a proposal left waiting. Something
# sensitive about the person is never one: applying is their own choice to share it.
REFUSALS = {
    "trust": "its name would look like Belong speaks for it",
    "official": "its name would look official",
    "wording": "its wording isn't allowed",
    "contact": "its name looks like contact details",
    "shape": f"a badge's name is 1 to {PUBLIC_NAME_WORDS} plain words",
    "look_alike": "a word in its name uses digits or another alphabet's letters to look like other letters",
    "impersonation": "it would speak for a person or an organization",
    "singles_out": "it would single out one person",
    "small_group": "a badge for one group or organization is a private badge, set up on the badge dashboard",
    "unchecked": "there's no way to check it",
    "illegal": "it's about something illegal",
    "harmful": "it's about something harmful",
    "proof": "Belong can't check it with that proof",
    "not_opened": "not enough people asked for it in time",
    "too_broad": "its name is too broad to check one way",
    "unverifiable": "Belong only offers badges it can verify",
}
# A badge nothing but answers to questions could show (an interest, a pastime, a taste, a fandom): refused by the fixed
# rule when its proof proposes a retired kind (public_proof_problem), and by Belong's review when no kind it can check
# shows it; and why a made badge still proven by answers was closed for its applicants and holders (_unverified_removed).
UNVERIFIABLE = "unverifiable"
# A name too broad to check one way: Belong's review may answer so (badge_review.read_review's "narrow") with narrower
# names it suggests, its own judgment for any badge. Each must pass the fixed name rule (public_name_problem) and the
# Warden's check (Warden.exit_badge_choices) and can't be the broad name again; at most NARROWER_MAX are kept on the
# refused proposal (narrower) and offered to its askers as choices. Nothing is made for the broad name.
TOO_BROAD = "too_broad"
NARROWER_MIN, NARROWER_MAX = 2, 5
# Applying for a made public badge (the module docstring's "Applying"; SPEC §2, "Public badges"). An application's states
# in the store and on the person's phone ("waiting" too, on the phone only, while the badge they asked for isn't open).
APP_STATES = ("proof", "checking", "held", "closed")
APP_START = "proof"  # every application starts waiting for its own proof: making a badge grants it to no one
# Why an application closed, in fixed words (the card says "Closed: <words>."): Belong's proof check refused it, couldn't
# check it, the badge was removed, or a held badge ran out. A badge Belong refused closes its asks with REFUSALS' words.
APP_CLOSED = {
    "not_shown": "the proof didn't show it",
    "not_genuine": "the proof didn't look genuine",
    "expired": "the proof has expired",
    "unreadable": "the proof couldn't be read",
    "wrong_kind": "that isn't the proof this badge needs",
    "not_allowed_where_you_are": "it isn't allowed in your country",
    "unchecked_proof": "Belong couldn't check the proof",
    "removed": "Belong removed the badge",
    "unverifiable": "Belong only offers badges it can verify",
    "lapsed": "it ran out",
    "tries": "the proof was sent back too many times",
}
CHECK_REFUSALS = ("not_shown", "not_genuine", "expired", "unreadable", "wrong_kind")  # what the proof check may refuse for
# A refusal is final, or the person may send again: a fixed rule over the codes, never the checker's choice. Proof that
# didn't show it, couldn't be read, was of the wrong kind or has run out can be replaced by better proof, so the
# application goes back to waiting for proof with that code (its "again", in fixed words on the card), until
# RESEND_MOST such refusals: that one closes it. Proof that didn't look genuine, a country's refusal, a removed badge,
# a check that never gave a verdict and a held badge that ran out are final. The proof is dropped at every decision,
# "send again" included.
# A questionnaire's answers sent back: the check names which answers fell short and how (SHORT_CODES, one per question
# or None), shown in fixed words (short_lines), never the answers and never the checker's words.
ANSWERS_SHORT = "answers_short"
SHORT_CODES = ("blank", "not_about_it", "copied_question", "not_real")
SHORT_WORDS = {"blank": "was left blank", "not_about_it": "isn't about its question",
               "copied_question": "repeats its question", "not_real": "doesn't read as a real answer"}
# Two photos whose names aren't plainly the same person's (proof_check.read_verdict's names_match false): said as that,
# never either name, so the applicant knows what to fix; never a mark that the proof didn't fit the badge (MISFIT).
NAMES_DIFFER = "names_differ"
# A link to a public profile whose page Belong couldn't open under proof_fetch's rules (PAGE_UNREACHABLE), or whose page
# doesn't show the applicant's own code (CODE_MISSING): found by code before any AI sees the page, said as that, so the
# applicant knows what to fix; never a mark that the proof didn't fit the badge (MISFIT).
PAGE_UNREACHABLE = "page_unreachable"
CODE_MISSING = "code_missing"
RESEND = ("not_shown", "unreadable", "wrong_kind", "expired", NAMES_DIFFER, PAGE_UNREACHABLE, CODE_MISSING)  # never
# ANSWERS_SHORT: no public badge is proven by answers (RETIRED_KINDS), as the Warden's and the audit's own copies say
# Refusals only code gives, never Belong's proof check (it can't name them): each sends the proof back like the check's.
CODE_REFUSALS = (NAMES_DIFFER, PAGE_UNREACHABLE, CODE_MISSING)
# A re-review that changed what a badge asks for sends applications being checked back to waiting for proof with this
# code (public_redecide), never counted as a proof sent back: the card and the chat say so in AGAIN's words.
BADGE_CHANGED = "badge_changed"
SENT_BACK = RESEND + (BADGE_CHANGED,)  # every reason an application may wait for proof again (its "again")
RESEND_MOST = 3
RESEND_SPENT = "tries"  # the RESEND_MOST-th proof sent back closes the application with this code, not the checker's
# Closures that stand for their applicant until the closed application is deleted by its own retention (APP_KEPT_DAYS):
# asking for the badge again meanwhile starts nothing, and they can't be dismissed early, so neither a proof that didn't
# look genuine nor tries run out are undone by asking again. Any other closed application starts again on a new ask,
# carrying over how many proofs were sent back.
APP_FINAL = ("not_genuine", RESEND_SPENT)
# Closures that keep nothing of the application, whatever was sent back before: the badge was removed, or what proved it
# is no proof any more (UNVERIFIABLE).
APP_REMOVED = ("removed", "unverifiable")
# Why a proof was sent back, said plainly as a refusal, then what would be accepted instead (the card shows it in the
# error color, above what to send).
AGAIN = {"not_shown": "That proof didn't clearly show you hold this badge. Please send one that does.",
         "unreadable": "That proof couldn't be read. Please send a clearer one.",
         "wrong_kind": "That isn't a kind of proof this badge accepts. Please send one that is.",
         "expired": "That proof has expired. Please send one that's still current.",
         NAMES_DIFFER: "The name on your ID doesn't match the name on your other document. Please send photos where "
                       "they match.",
         PAGE_UNREACHABLE: "Belong couldn't open that page. Please send the link again once the page is public.",
         CODE_MISSING: "Your code wasn't on that page. Please send the link again once your code is on your profile.",
         BADGE_CHANGED: "Belong changed what this badge asks for. Please send what its card asks for."}
# Which part of what was sent a proof sent back is about (proof_check.read_verdict reads it strictly, offered only the
# parts that were sent), so the applicant knows which to send again: the credential document's photo, or the one photo
# sent (document), the identity document's photo when two were sent (id), the number they typed (number), or the link to
# their profile and its page (profile). Kept on the application with its code (again_part) only while it waits for proof
# again, only with a code it is said with (PART_CODES) and only a part its badge's kinds can take (part_fits); shown to
# its own applicant alone, in fixed words built from the code and the part (again_words, AGAIN_PART), never the check's
# own words, never which checklist items it judged, never how close it came. Everything together, or no one part, keeps
# AGAIN's own words.
PROOF_PARTS = ("document", "id", "number", "profile")
PART_CODES = ("not_shown", "unreadable", "wrong_kind", "expired")
AGAIN_PART = {
    ("not_shown", "document"): "The document you sent didn't clearly show you hold this badge. Please send one that does.",
    ("not_shown", "id"): "The photo of your ID didn't clearly show it. Please send one that does.",
    ("not_shown", "number"): "Belong couldn't find that number in the register. Please send it exactly as the register "
                             "shows it.",
    ("not_shown", "profile"): "Your profile didn't clearly show you hold this badge. Please send one that does.",
    ("unreadable", "document"): "The photo of your document couldn't be read. Please send a clearer one.",
    ("unreadable", "id"): "The photo of your ID couldn't be read. Please send a clearer one.",
    ("unreadable", "number"): "That number couldn't be read. Please send it exactly as the register shows it.",
    ("unreadable", "profile"): "Your profile page couldn't be read. Please send a link to a page that can be.",
    ("wrong_kind", "document"): "The document you sent isn't the kind this badge needs. Please send one that is.",
    ("wrong_kind", "id"): "What you sent as your ID isn't an official identity document. Please send one that is.",
    ("wrong_kind", "number"): "That number isn't the kind this badge needs. Please send one that is.",
    ("wrong_kind", "profile"): "That profile isn't on a site that shows this badge. Please send one that is.",
    ("expired", "document"): "The document you sent has expired. Please send one that's still current.",
    ("expired", "id"): "Your ID has expired. Please send one that's still current.",
    ("expired", "number"): "The registration for that number has expired. Please send one that's still current.",
    ("expired", "profile"): "Your profile shows it has expired. Please send one that shows it's still current.",
}


def part_fits(part, kinds, together) -> bool:
    """Whether a badge's kinds can take a part of what was sent (PROOF_PARTS): a document's photo for a document kind,
    an identity document's own photo only for two photos sent together (two_slots), a number for a register, a profile
    for a code on one."""
    kinds = tuple(kinds or ())
    return (part == "document" and any(k in PHOTO_KINDS for k in kinds)) or (part == "id" and two_slots(kinds, together)) \
        or (part == "number" and any(k in NUMBER_KINDS for k in kinds)) \
        or (part == "profile" and any(k in LINK_KINDS for k in kinds))


def again_words(code, part=None) -> str:
    """Why a proof was sent back, in fixed words: the code's and the part's own (AGAIN_PART), else the code's (AGAIN),
    else ""."""
    return AGAIN_PART.get((code, part)) or AGAIN.get(code) or ""
# A badge's proof that doesn't fit what it stands for goes back to Belong's review, which may give it other proof kinds,
# another severity, or keep it (DemoSession.public_rereviews): when the review rules change (badge_review.RULES_VERSION,
# for every made badge decided under an older one), and at most once per rules version for one of these codes, sent with
# the review request as data: the setup step says the kinds aren't realistic for it (SETUP_FITS), or proofs keep being
# sent back as not fitting (MISFIT codes) for MISFIT_APPLICANTS different applicants, counted on their applications
# (keyed hashes), never shown.
SETUP_FITS = ("fits", "no_such_issuer", "too_heavy", "too_light")
RECHECKS = ("no_such_issuer", "too_heavy", "too_light", "sent_back_often")
MISFIT = ("not_shown", "wrong_kind", ANSWERS_SHORT)
MISFIT_APPLICANTS = 5
# What the country step of the proof check may close one application for (proof_check.read_country): the badge stands
# for something against the law, or plainly unacceptable, in the country of the applicant's identity document. It closes
# that person's application alone; the badge stays as it is for everyone else.
COUNTRY_REFUSAL = "not_allowed_where_you_are"
# The only country an application's check is ever given: the ISO 3166-1 alpha-2 code of the applicant's identity
# document, from the ID check (accounts.AccountStore.id_country), read when the check runs and never held with the proof.
COUNTRY_CODE = re.compile(r"[A-Z]{2}")
# A check or a setup that gave no verdict (the provider down, a timeout, an answer that isn't one) is tried again soon, on
# a short fixed backoff, and the card says checking is taking longer (CHECK_LATE) from the first such try; after the last
# step the application closes ("unchecked_proof"). Never a silent half hour.
CHECK_BACKOFF_MINUTES = (1, 5, 15)
CHECK_TRIES = len(CHECK_BACKOFF_MINUTES) + 1  # checks that give no verdict before an application closes
CHECK_LATE = "Checking is taking longer than usual. Belong will keep trying."
PROOF_HOLD_HOURS = 24  # a proof held this long without a decision is dropped and its application closes
PROOFS_HELD_MAX = 200  # proofs held at once across the whole store; past it a new one waits
HELD_DAYS = 365  # a badge that lapses is held at most this long from its check
APP_KEPT_DAYS = NOTICE_DAYS  # what a fixed rule keeps of a closed application (never shown) is deleted after this
# Why an application closed, held in memory only until its applicant's own agent says it (BadgeBook._note_closed).
CLOSED_NOTE_HOURS = 24
CLOSED_NOTES_MAX = 1000
PROOF_TYPES = ("image/jpeg", "image/png", "image/webp")
PROOF_MAX_BYTES = 4 * 1024 * 1024
PROOF_TEXT_MAX = 120
NO_APPLICATION = "That application isn't waiting for proof."
LEAVE_NONE = "There's no application or badge of yours to leave."
PROOF_BUSY = "Belong is checking a lot of proof right now. Try again later."
PROOF_PROBLEMS = {
    "none": "Send the photo, text or link your proof needs.",
    "two_photos": "This badge needs two different photos: the document that grants it, and your ID.",
    "id_photo": "This badge doesn't take a second photo.",
    "id_known": "Your ID check already shows your ID, so this badge doesn't take a photo of it.",
    "together": "This badge needs everything its card asks for, sent together.",
    "link": "Send the https link to your own profile on one of the sites the card lists.",
    "not_link": "This badge doesn't take a link.",
    "no_sites": "Belong couldn't find where this badge's profiles are. Send another kind of proof.",
    "answers": f"Answer every question, each in one line of at most {ANSWER_MAX} characters.",
    "not_answers": "This badge takes answers to its questions, not a photo or a number.",
    "not_questions": "This badge takes a photo or a number, not answers.",
    "email": "Belong can't check an email address yet. Send a photo, or a register or license number.",
    "photo": f"A photo is a JPEG, PNG or WebP image of at most {PROOF_MAX_BYTES // (1024 * 1024)} MB.",
    "text": f"The text is one line of at most {PROOF_TEXT_MAX} characters.",
}
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_MAGIC = {"image/jpeg": (b"\xff\xd8\xff",), "image/png": (b"\x89PNG\r\n\x1a\n",)}


def _photo_problem(photo, mime) -> bool:
    """Whether a photo breaks the fixed rule: bytes of at most PROOF_MAX_BYTES whose type is one of PROOF_TYPES and
    whose first bytes say so."""
    if not isinstance(photo, (bytes, bytearray)) or not 0 < len(photo) <= PROOF_MAX_BYTES or mime not in PROOF_TYPES:
        return True
    head = bytes(photo[:12])
    if mime == "image/webp":
        return not (head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    return not any(head.startswith(m) for m in _MAGIC[mime])


def two_slots(kinds, together) -> bool:
    """Whether a badge's proof takes two photos sent together: the credential document's (ISSUER_DOC, in photo) and an
    identity document's (ID_DOC, in id_photo), whose names the check compares. Only when Belong's review chose both kinds
    and that they are needed together; with any one of them enough, one photo of either."""
    kinds = tuple(kinds or ())
    return bool(together) and ID_DOC in kinds and ISSUER_DOC in kinds


def _covers(kinds, together, sent, by_id_check: bool = False) -> bool:
    """Whether what was sent (a dict with photo, id_photo, text, link: present or not) gives every one of a badge's
    kinds, as a badge proven by its kinds together needs before it is checked: each document photo in its own slot (one
    slot when only one of them is chosen), a register number as text, a link for a code on a profile; an identity
    document by the applicant's own ID check (by_id_check: its verified name stands in for that document's photo). Any
    badge whose kinds aren't needed together is covered by anything its own rule took."""
    kinds = [k for k in PROOF_KINDS if k in tuple(kinds or ())]
    if not together or len(kinds) < 2:
        return True
    has = {k: sent.get(k) not in (None, b"", "") for k in ("photo", "id_photo", "text", "link")}
    for k in kinds:
        if k == ID_DOC:
            ok = by_id_check or (has["id_photo"] if two_slots(kinds, together) else has["photo"])
        elif k == ISSUER_DOC:
            ok = has["photo"]
        elif k in NUMBER_KINDS:
            ok = has["text"]
        elif k in LINK_KINDS:
            ok = has["link"]
        else:  # a kind nothing can send yet (PROOF_NOT_YET), or questions (never together): never covered
            ok = False
        if not ok:
            return False
    return True


def site_problem(site) -> bool:
    """Whether one site a badge's setup names breaks the fixed rule: a bare lowercase domain name of at most SITE_MAX
    characters (letters, digits and hyphens in dot-separated labels, two or more of them, the last letters only), so
    never a scheme, a path, a port, a user part, an IP address or an internationalized name (no label starts with
    "xn--"), and never one of SITE_NOT_PUBLIC's endings or a name made for examples."""
    if not isinstance(site, str) or not _SITE.fullmatch(site):
        return True
    labels = site.split(".")
    if any(x.startswith("xn--") for x in labels) or labels[-1] in SITE_NOT_PUBLIC or "localhost" in labels:
        return True
    return len(labels) >= 2 and labels[-2] == "example"


def stored_sites(text):
    """The sites a badge's setup named as the store keeps them (a JSON list of SITES_MIN to SITES_MAX different sites,
    each by site_problem's rule), or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and SITES_MIN <= len(got) <= SITES_MAX and len(set(map(str, got))) == len(got)
            and not any(site_problem(x) for x in got)):
        return None
    return got


def host_allowed(host, sites) -> bool:
    """Whether a host is one of a badge's sites exactly, or its www. host: never any other subdomain, so a page someone
    made under a domain where people get subdomains of their own (or a public suffix a setup named) never counts, and
    a person's own site never does."""
    if not isinstance(host, str) or not isinstance(sites, (list, tuple)):
        return False
    return any(isinstance(x, str) and not site_problem(x) and host in (x, "www." + x) for x in sites)


def _link_folded(link) -> str:
    """A link as a site might read it back onto a page: percent-decoded until it no longer changes ("+" as a space),
    in its compatibility form, case-folded, letters and digits alone."""
    from urllib.parse import unquote_plus
    text = str(link)
    for _ in range(8):
        decoded = unquote_plus(text)
        if decoded == text:
            break
        text = decoded
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def link_carries_code(link, code=None) -> bool:
    """Whether a link itself carries a profile code, so a page that repeats its own address (a search, a page saying it
    found nothing) would show the code without anyone putting it on a profile: the code's prefix, or the rest of the
    application's own code when it is given, anywhere in the link however it is encoded (_link_folded)."""
    folded = _link_folded(link)
    if _link_folded(PROFILE_CODE_PREFIX) in folded:
        return True
    return isinstance(code, str) and code.startswith(PROFILE_CODE_PREFIX) \
        and _link_folded(code[len(PROFILE_CODE_PREFIX):]) in folded


def link_problem(link, sites) -> bool:
    """Whether a link to a public profile breaks the fixed rule: an https address of at most LINK_MAX characters, plain
    ASCII with no spaces, no user part, no port but 443, no fragment, whose host is one of the badge's sites or a
    host they name exactly or its www. host (host_allowed), and that carries no profile code (link_carries_code)."""
    from urllib.parse import urlsplit
    if not isinstance(link, str) or not 0 < len(link) <= LINK_MAX or not link.isascii() \
            or any(c in link for c in " \t\r\n\\#") or any(unicodedata.category(c) == "Cc" for c in link):
        return True
    try:
        parts = urlsplit(link)
        port = parts.port
    except ValueError:
        return True
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or "@" in parts.netloc \
            or port not in (None, 443) or parts.netloc.lower() not in (host, host + ":443") or not _SITE.fullmatch(host) \
            or any(x.startswith("xn--") for x in host.split(".")):
        return True
    return not host_allowed(host, sites) or link_carries_code(link)


def profile_code(key: bytes, ref, app_key, salt) -> str | None:
    """An application's one-time code for a public profile: PROFILE_CODE_PREFIX and PROFILE_CODE_LENGTH base32 letters
    and digits of a keyed hash of its badge, its keyed name and its random salt (code_salt), so it is different for every
    application, never stored and useless without Belong's key. None without a salt."""
    if not isinstance(salt, str) or not salt:
        return None
    raw = hmac.new(key, f"profile_code|{ref}|{app_key}|{salt}".encode(), hashlib.sha256).digest()
    letters = "abcdefghijklmnopqrstuvwxyz234567"
    n = int.from_bytes(raw[:8], "big")
    return PROFILE_CODE_PREFIX + "".join(letters[(n >> (5 * i)) & 31] for i in range(PROFILE_CODE_LENGTH))


def code_on_page(code, page) -> bool:
    """Whether an application's code is in a page's text, exactly: a fixed match by code, never the AI's judgment."""
    return isinstance(code, str) and bool(PROFILE_CODE_SHAPE.fullmatch(code)) and isinstance(page, str) and code in page


def mark_code(code, page) -> str:
    """A page's text as Belong's proof check is sent it: the application's own code replaced by PROFILE_CODE_MARK
    wherever it is, and any text already shaped like the mark taken out first, so the AI sees where the code sat
    (in the owner's own words, or only in someone else's) and never the code."""
    text = str(page).replace(PROFILE_CODE_MARK, " ")
    return text.replace(code, PROFILE_CODE_MARK) if isinstance(code, str) and code else text


def proof_problem(photo, mime, text, id_photo=None, id_mime=None, link=None):
    """The fixed rule on proof sent for an application: a PROOF_PROBLEMS code, or None. A photo (and an identity
    document's photo, id_photo) is bytes of at most PROOF_MAX_BYTES whose type is one of PROOF_TYPES and whose first
    bytes say so; text is one plain line of at most PROOF_TEXT_MAX characters (a register or license number: an email
    address is refused, as Belong sends no code to one yet and an address alone never shows it is theirs); a link is a
    string of at most LINK_MAX characters (its own rule, with the badge's sites, is link_problem); at least one of them.
    Whether a badge takes or needs each is the badge's own rule (public_proof)."""
    has_photo, has_text = photo not in (None, b""), text not in (None, "")
    has_id, has_link = id_photo not in (None, b""), link not in (None, "")
    if not (has_photo or has_text or has_id or has_link):
        return "none"
    if has_link and not (isinstance(link, str) and len(link) <= LINK_MAX):
        return "link"
    if has_photo and _photo_problem(photo, mime):
        return "photo"
    if has_id and _photo_problem(id_photo, id_mime):
        return "photo"
    if has_text:
        if not isinstance(text, str) or not text.strip() or len(text) > PROOF_TEXT_MAX \
                or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text):
            return "text"
        if any(c in text for c in "@\uff20\ufe6b"):
            return "email"
    return None


def _rereview_failed(db, row, now, version: int) -> bool:
    """Inside a transaction: one more failed re-review of a made badge (BadgeBook.public_rereview_failed). Under
    REVIEW_TRIES it waits REVIEW_RETRY_MINUTES; the last one keeps the badge as it is, under this rules version, its
    RECHECKS code spent. Whether it was kept."""
    tries = int(row["review_tries"] or 0) + 1
    if tries >= REVIEW_TRIES:
        db.execute("UPDATE public_badges SET rules=?, recheck=NULL, review_tries=0, review_failed_at=NULL WHERE ref=?",
                   (int(version), row["ref"]))
        return True
    db.execute("UPDATE public_badges SET review_tries=?, review_failed_at=? WHERE ref=?", (tries, str(now), row["ref"]))
    return False


def proven_line(severity, kinds, together=False):
    """How a held badge was verified, in fixed words from its proof kinds alone (PROVEN_KIND), joined by "and" when they
    were all sent together and by "or" when any one was enough: the same for every holder of it, so a badge proven by
    answers never reads as one proven by a document. Its severity is Belong's own and never shown (the owner's choice);
    it is still needed here, so a badge not yet given one has no line (None)."""
    kinds = [k for k in PROOF_KINDS if k in tuple(kinds or ())]
    if severity not in SEVERITIES or not kinds:
        return None
    return "Verified by " + _joined([PROVEN_KIND[k] for k in kinds], together, " or ") + "."


def _joined(words, together, alone: str) -> str:
    """Words joined as one proof ("a, b and c") when together, else each on its own (joined by alone)."""
    if together and len(words) >= 2:
        return ", ".join(words[:-1]) + " and " + words[-1]
    return alone.join(words)


def short_lines(short) -> list:
    """Which answers fell short and how, in fixed words (SHORT_WORDS), from one code or None per question: "Answer 2
    was left blank." Never the answer itself."""
    if not isinstance(short, (list, tuple)):
        return []
    return [f"Answer {n} {SHORT_WORDS[c]}." for n, c in enumerate(short, 1) if c in SHORT_WORDS]


def stored_short(text, n=None):
    """An application's short codes as the store keeps them (a JSON list of SHORT_CODES or None, at least one code),
    or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and QUESTIONS_MIN <= len(got) <= QUESTIONS_MAX
            and all(c is None or c in SHORT_CODES for c in got) and any(got)) or (n is not None and len(got) != n):
        return None
    return got


def backoff_due(failed_at, tries, now) -> bool:
    """Whether a check or setup that failed tries times, the last at failed_at, may be tried again now: after
    CHECK_BACKOFF_MINUTES' step for that try."""
    if not failed_at:
        return True
    step = CHECK_BACKOFF_MINUTES[min(max(int(tries or 1), 1), len(CHECK_BACKOFF_MINUTES)) - 1]
    return _minutes_since(failed_at, now) >= step


def answers_problem(answers, n) -> str | None:
    """The fixed rule on answers sent for a questionnaire badge: exactly one answer for each of its n questions, each
    one plain line of 1 to ANSWER_MAX characters. "answers", or None."""
    if not (type(answers) in (list, tuple) and isinstance(n, int) and QUESTIONS_MIN <= n <= QUESTIONS_MAX
            and len(answers) == n):
        return "answers"
    for a in answers:
        if not isinstance(a, str) or not a.strip() or len(a) > ANSWER_MAX \
                or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in a):
            return "answers"
    return None


def proof_line(kinds, together=False) -> str:
    """What to send, in fixed words built from the proof kinds alone (KIND_SEND, or KIND_SEND_SHORT when those don't fit
    in GUIDE_MAX), joined by "and" when they are needed together and by ", or" when any one is enough: the same for
    every badge with them."""
    kinds = [k for k in PROOF_KINDS if k in tuple(kinds or ())]
    if QUESTIONS in kinds:
        return "Answer these questions."
    if not kinds:
        return "Send the proof this badge needs."
    line = "Send " + _joined([KIND_SEND[k] for k in kinds], together, ", or ") + "."
    return line if len(line) <= GUIDE_MAX else "Send " + _joined([KIND_SEND_SHORT[k] for k in kinds], together,
                                                                  ", or ") + "."


def stored_checklist(text):
    """A badge's checklist of what its proof must show as the store keeps it (a JSON list of CHECKLIST_MIN to
    CHECKLIST_MAX short strings), or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and CHECKLIST_MIN <= len(got) <= CHECKLIST_MAX
            and all(isinstance(i, str) and 0 < len(i) <= CHECK_ITEM_MAX for i in got)):
        return None
    return got


def place_country(code):
    """An ISO 3166-1 alpha-2 code the published world list knows as a country's own code, or None."""
    if not (isinstance(code, str) and COUNTRY_CODE.fullmatch(code)):
        return None
    known = world_country(code)
    return code if known is not None and known[0] == code else None


def place_countries() -> list:
    """Every country an applicant may say they hold a badge in: the published world list's codes, sorted."""
    return sorted(code for code, _ in world_countries())


def region_listed(regions, region) -> bool:
    """Whether a region may be picked: one of the names its country's own research gave (regions)."""
    return isinstance(regions, list) and isinstance(region, str) and region in regions


def region_problem(name) -> bool:
    """Whether one region's name breaks the fixed rule: 1 to REGION_MAX characters of letters in words joined by a
    space, a hyphen, an apostrophe, a full stop or a comma and a space, no digits, nothing else."""
    return not (isinstance(name, str) and 0 < len(name) <= REGION_MAX and _REGION.fullmatch(name))


def stored_list(text, lo: int, hi: int, most: int):
    """A JSON list of lo to hi different short strings (at most most characters each) as the store keeps it, or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and lo <= len(got) <= hi and all(isinstance(i, str) and 0 < len(i) <= most
                                                                    for i in got) and len(set(got)) == len(got)):
        return None
    return got


def stored_where(text):
    """Where a badge's proof comes from as the store keeps it (a JSON list of 1 to WHERE_MAX entries, each exactly
    {"country": an ISO 3166-1 alpha-2 code's shape, "proof": a short string}, no country twice), or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and max(1, WHERE_MIN) <= len(got) <= WHERE_MAX
            and all(isinstance(e, dict) and set(e) == {"country", "proof"} and isinstance(e["country"], str)
                    and COUNTRY_CODE.fullmatch(e["country"]) and isinstance(e["proof"], str)
                    and 0 < len(e["proof"]) <= WHERE_ITEM_MAX for e in got)
            and len({e["country"] for e in got}) == len(got)):
        return None
    return got


def stored_missing(text, n=None):
    """Which items of its badge's checklist a refused proof didn't show, as the store keeps them on an application (a
    JSON list of different item numbers from 1, at least one, each within n when n is given), or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and 1 <= len(got) <= CHECKLIST_MAX and len(set(got)) == len(got)
            and all(type(i) is int and 1 <= i <= (n if isinstance(n, int) else CHECKLIST_MAX) for i in got)):
        return None
    return sorted(got)


def missing_lines(checklist, missing) -> list:
    """What a refused proof didn't show, in its badge's own checked words: the checklist items it failed, in order.
    Never the check's own words and never anything of the proof."""
    if not isinstance(checklist, list) or not isinstance(missing, list):
        return []
    return [checklist[i - 1] for i in missing if type(i) is int and 1 <= i <= len(checklist)]


def stored_names(text):
    """The narrower names a refused proposal offers (a JSON list of 1 to NARROWER_MAX names), or None."""
    try:
        got = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(got, list) and 1 <= len(got) <= NARROWER_MAX
            and all(isinstance(n, str) and 0 < len(n) <= NAME_MAX for n in got)):
        return None
    return got


def stored_questions(text):
    """A badge's questions as the store keeps them (a JSON list), or None when there are none or they aren't a list of
    QUESTIONS_MIN to QUESTIONS_MAX strings."""
    try:
        qs = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not (isinstance(qs, list) and QUESTIONS_MIN <= len(qs) <= QUESTIONS_MAX and all(isinstance(q, str) for q in qs)):
        return None
    return qs


def send_words(kinds, guide, questions, setup, together=False) -> tuple:
    """What an application waiting for proof says to send, the same for everyone applying for the badge: (the line,
    the questions or None). A questionnaire badge: its questions with its own line (or proof_line's), or while it has
    none, QUESTIONS_SOON before its setup and QUESTIONS_NONE once that failed. Any other badge: its own line, written
    once with the badge's setup and let through by the Warden (Warden.exit_badge_setup), else proof_line's fixed
    words."""
    kinds = [k for k in PROOF_KINDS if k in tuple(kinds or ())]
    line = guide if isinstance(guide, str) and guide.strip() and len(guide) <= GUIDE_MAX else None
    if QUESTIONS in kinds:
        qs = stored_questions(questions)
        if qs is None:
            return (QUESTIONS_NONE if setup in SETUP_STATES else QUESTIONS_SOON), None
        return line or proof_line(kinds), qs
    return line or proof_line(kinds, together), None


def _approval(verdict):
    """An approval as Belong's review gives it (badge_review.read_review) or Belong staff do, read by its fixed shape:
    ("approve", one or more different proof kinds of PROOF_KINDS, never a retired one, whether it lapses, a severity) and, as a fifth
    part, whether its kinds are needed together (a bool; missing reads as any one being enough). Returns it as
    ("approve", kinds in PROOF_KINDS order, lapses, severity, together), together only with two or more kinds, or None.
    Which kinds, and whether together, are the review's choice for that badge: no rule here ties them to its severity."""
    if not (isinstance(verdict, tuple) and len(verdict) in (4, 5) and verdict[0] == "approve"):
        return None
    _, kinds, lapses, severity = verdict[:4]
    together = verdict[4] if len(verdict) == 5 else False
    if not (isinstance(kinds, tuple) and 1 <= len(kinds) <= len(PROOF_KINDS) and len(set(kinds)) == len(kinds)
            and all(k in PROOF_KINDS for k in kinds) and isinstance(lapses, bool) and severity in SEVERITIES
            and isinstance(together, bool) and not any(k in RETIRED_KINDS for k in kinds)):
        return None
    kinds = tuple(k for k in PROOF_KINDS if k in kinds)
    return "approve", kinds, lapses, severity, together and len(kinds) >= 2


def _approval_ok(verdict) -> bool:
    return _approval(verdict) is not None


def check_open(row, held, proof_id) -> bool:
    """Whether a proof check's verdict may be taken for an application: it is still being checked, a proof is held for
    it, and that proof is the one the check was sent (its random id)."""
    return (row is not None and row["state"] == "checking" and isinstance(held, dict) and isinstance(proof_id, str)
            and hmac.compare_digest(str(held.get("id")), proof_id))


RULE_CODES = ("trust", "official", "wording", "contact", "shape", "look_alike", "proof")
# Refusals that are Belong's review agent's own judgment (never the fixed rule's, never a proposal left waiting): one
# decided under older review rules is retired when they change (BadgeBook.public_refusals_retired).
JUDGED = tuple(c for c in REFUSALS if c not in RULE_CODES and c != "not_opened")
_REF = re.compile(r"[0-9a-f]{12}")
_JOINERS = "'’-"


def public_display(text) -> str:
    """A public badge's name as it is kept and shown: trimmed, single spaces, no full stop or other end punctuation,
    the first letter upper case."""
    t = " ".join(str(text or "").split()).rstrip(".!?,;:")
    return t[:1].upper() + t[1:]


def public_key(text) -> str:
    """The one key every way of writing one public badge's name reads as: case, widths, accents and other scripts'
    look-alike letters folded (banned.base), its words joined by one space, and its last word (the name's head noun),
    if it has more than 3 letters and ends in one "s", read without it (the plural reading schema.name_problems uses);
    other words stay as written. i and l stay apart ("mail" and "mall" are two names)."""
    words = re.findall(r"[^\W_]+", banned_base(str(text or "")))
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return " ".join(words)


# The script combinations a word may hold: one script, or one of the sets Unicode's "highly restrictive" profile
# (UTS #39, section 5.2) allows, the scripts a writing system normally puts in one word (Han with kana; Han with
# Bopomofo; Han with Hangul; each with Latin). Latin, Greek and Cyrillic, whose letters pass for each other, never mix.
_SCRIPTS_TOGETHER = (frozenset({"LATIN", "HAN", "HIRAGANA", "KATAKANA"}), frozenset({"LATIN", "HAN", "BOPOMOFO"}),
                     frozenset({"LATIN", "HAN", "HANGUL"}))
# The scripts those sets write together with Han: written without spaces between words, so one word may hold a number
# among its letters, and no digit passes for one of their letters. Read from the sets above, never a list of its own.
_RUN_ON = frozenset().union(*_SCRIPTS_TOGETHER) - {"LATIN"}
# A letter block beside a number reads as a code (a level, grade, size, class, unit or ordinal), not as a disguised
# word, while it has at most this many letters; a digit among more letters is a digit standing in for one.
CODE_LETTERS = 3
# After a number, a code's lowercase letters are an ordinal or a unit: at most this many.
CODE_SUFFIX = 2


def _script(c: str):
    """The script a letter is written in, read from its Unicode name; None for a modifier letter, which takes the
    script of the letter before it (a length or repeat mark). Width forms read as their script, and the CJK ideographs
    as Han."""
    if unicodedata.category(c) == "Lm":
        return None
    try:
        words = unicodedata.name(c).split()
    except ValueError:
        return "?"
    if words[0] in ("HALFWIDTH", "FULLWIDTH") and len(words) > 1:
        words = words[1:]
    return "HAN" if words[0] in ("CJK", "IDEOGRAPHIC") else words[0]


def _named_for(c: str, script) -> bool:
    """Whether a mark, digit or punctuation mark is its letters' script's own: its Unicode name starts with that
    script ("DEVANAGARI VOWEL SIGN ...", "THAI DIGIT ...", "ARABIC-INDIC DIGIT ...")."""
    try:
        first = unicodedata.name(c).split()[0]
    except ValueError:
        return False
    return bool(script) and script in first.split("-")


def _reads_as_letter(digits: list) -> bool:
    """A number of one digit that the trust words' reading (folded) takes for a letter (0 for o, 1 for l, ...)."""
    return len(digits) == 1 and folded(digits[0]).isalpha()


def _cased_or_digit(text: str) -> bool:
    return len(text) == 1 and (text.isdigit() or text.lower() != text.upper())


def _code_problem(runs: list) -> bool:
    """One stretch of letters and digits with no run-on script's letter in it, as runs [("L"|"D", chars)]: all
    letters, all digits, or a code. A code is one letter block and one number, side by side: before the number, one
    letter, or up to CODE_LETTERS capitals (more when the number isn't one digit read as a letter); after it, up to
    CODE_SUFFIX lowercase letters, one letter or up to CODE_LETTERS capitals. Or numbers with one letter between each
    two (a times sign, a grid). A lone 0 never touches letters (it is the O it looks like); letters on both sides of a
    number, a capital block in mixed case and anything longer are look-alikes. Uncased letters (no capitals in their
    script) count as capitals."""
    if len(runs) == 1:
        return False
    if any(k == "D" and cs == ["0"] for k, cs in runs):
        return True
    one_case = lambda cs: all(c.isupper() or c.lower() == c.upper() for c in cs)
    if len(runs) == 2:
        (k1, a), (_, b) = runs
        if k1 == "L":
            return not (len(a) == 1 or (one_case(a) and len(a) <= CODE_LETTERS)
                        or (all(c.isupper() for c in a) and not _reads_as_letter(b)))
        return not (len(b) == 1 or (one_case(b) and len(b) <= CODE_LETTERS)
                    or (all(c.islower() for c in b) and len(b) <= CODE_SUFFIX))
    return not (runs[0][0] == "D" and runs[-1][0] == "D" and all(len(cs) == 1 for k, cs in runs if k == "L"))


def _look_alike(word: str) -> bool:
    """A word that slips digits or another alphabet's letters in to pass for other letters, read in its compatibility
    form (NFKC: widths and superscript or modifier letters as the letters they are). It passes when:
    - its cased letters and digits are all compatibility forms (a word typed full width) or none of them (no
      superscript, small or full-width letter or digit slipped in among ordinary ones);
    - every character is a letter, a digit, a joiner (apostrophe, hyphen) or, between two letters of one script, that
      script's own punctuation; every mark follows a letter and is that letter's script's own or a shared accent
      (never an overlay or enclosing mark);
    - its letters are in one script, or in one set of _SCRIPTS_TOGETHER; where Latin meets a run-on script it meets it
      once, beside one letter or up to CODE_LETTERS capitals (an initialism), so no such letter sits inside a Latin
      word or against a longer Latin block;
    - in each part between joiners, every stretch of letters and digits (a run-on script's letters end a stretch: no
      digit passes for one of them) is all letters, all digits, or a code (_code_problem), with digits that are ASCII
      or its letters' script's own; and no part that is only a number sits between two parts of letters."""
    forms = {unicodedata.normalize("NFKC", c) != c for c in word if _cased_or_digit(unicodedata.normalize("NFKC", c))}
    if len(forms) > 1:
        return True
    word = unicodedata.normalize("NFKC", word)
    if all(c.isdecimal() or c in _JOINERS for c in word):
        return False
    parts, chars = [[]], []  # chars: (character, kind, script) for every letter and digit, joiners left out
    for i, c in enumerate(word):
        cat = unicodedata.category(c)
        prev = chars[-1] if chars and parts[-1] else None
        if c in _JOINERS:
            parts.append([])
        elif cat.startswith("M"):
            if prev is None or prev[1] != "L" or cat == "Me":
                return True
            if not (_named_for(c, prev[2]) or (unicodedata.name(c, "").startswith("COMBINING")
                                                and unicodedata.combining(c) > 1)):
                return True
        elif c.isdecimal() or c.isalpha():
            script = _script(c) if c.isalpha() else None
            if c.isalpha() and script is None:
                if prev is None or prev[1] != "L":
                    return True
                script = prev[2]
            chars.append((c, "D" if c.isdecimal() else "L", script))
            parts[-1].append(chars[-1])
        elif (cat == "Po" and prev and prev[1] == "L" and i + 1 < len(word) and word[i + 1].isalpha()
              and _script(word[i + 1]) == prev[2] and _named_for(c, prev[2])):
            parts.append([])
        else:
            return True
    letters = [x for x in chars if x[1] == "L"]
    scripts = {s for _, _, s in letters}
    if len(scripts) > 1 and not any(scripts <= together for together in _SCRIPTS_TOGETHER):
        return True
    meets = [i for i in range(len(chars) - 1) if chars[i][1] == chars[i + 1][1] == "L"
             and "LATIN" in (chars[i][2], chars[i + 1][2]) and chars[i][2] != chars[i + 1][2]]
    if len(meets) > 1:
        return True
    if meets:
        i = meets[0] if chars[meets[0]][2] == "LATIN" else meets[0] + 1
        step = -1 if i == meets[0] else 1
        block = []
        while 0 <= i < len(chars) and chars[i][1] == "L" and chars[i][2] == "LATIN":
            block.append(chars[i][0])
            i += step
        if not (len(block) == 1 or (len(block) <= CODE_LETTERS and all(c.isupper() for c in block))):
            return True
    for part in parts:
        stretches, runs = [], []
        for c, kind, script in part:
            if kind == "L" and script in _RUN_ON:
                stretches.append(runs)
                runs = []
                continue
            if runs and runs[-1][0] == kind:
                runs[-1][1].append(c)
            else:
                runs.append((kind, [c]))
        stretches.append(runs)
        for runs in filter(None, stretches):
            if len(runs) > 1:
                own = {_script(c) for k, cs in runs if k == "L" for c in cs}
                if any(not ("0" <= c <= "9" or any(_named_for(c, s) for s in own)) for k, cs in runs if k == "D"
                       for c in cs):
                    return True
            if _code_problem(runs):
                return True
    filled = [p for p in parts if p]
    for i, p in enumerate(filled):
        if len(filled) > 1 and all(kind == "D" for _, kind, _ in p):
            if [c for c, _, _ in p] == ["0"]:
                return True
            if 0 < i < len(filled) - 1 and filled[i - 1][-1][1] == "L" and filled[i + 1][0][1] == "L":
                return True
    return False


def public_name_problem(name):
    """The fixed rule every ask for a public badge meets first: a REFUSALS code, or None. Never repeats the text.
    Impersonation, singling someone out, whether it can be checked, and whether it is about something illegal or harmful
    are left to Belong's review: no fixed rule can tell them for every name. Saying something sensitive about the person
    is no reason: applying is their own choice to share it."""
    if not isinstance(name, str) or not name.strip():
        return "shape"
    if contact_problems(name):
        return "contact"
    if text_problems(name, NAME_MAX):
        return "shape"
    if banned_problems(name, "badge"):
        return "wording"
    if vouching_problems(name):
        return "official"
    f = folded(name)
    words = set(re.findall(r"\w+", f))
    joined = "".join(re.findall(r"\w+", f))
    bad = {w for fw, w in _FOLDED_WORDS.items() if fw in words or (len(fw) >= _INSIDE_MIN and fw in joined)}
    if bad:
        return "official" if bad <= {"official", "verified"} else "trust"
    parts = name.split()
    if not 1 <= len(parts) <= PUBLIC_NAME_WORDS:
        return "shape"
    for w in parts:
        core = w.strip(_JOINERS)
        if not core:
            return "shape"
        if _look_alike(core):
            return "look_alike"
    return None


def public_proof_problem(proof, lapses, kinds=PROOF_KINDS):
    """The fixed rule on the proof a person's agent proposes for a public badge: one to len(PROOF_KINDS) different kinds,
    each one Belong can check now (kinds: those of PROOF_KINDS badge_review.allowed_kinds gives), and lapses true or
    false. No kind at all (the agent found nothing Belong can check that shows it), or a retired kind anywhere in it
    (answers to questions, alone or among others), is UNVERIFIABLE: Belong offers only badges it can verify, and never
    falls back to answers. "unverifiable", "proof", or None."""
    if type(proof) in (list, tuple) and (not proof or any(type(k) is str and k in RETIRED_KINDS for k in proof)):
        return UNVERIFIABLE
    if not (type(proof) in (list, tuple) and 1 <= len(proof) <= len(PROOF_KINDS) and len(set(map(str, proof))) == len(proof)
            and all(type(k) is str and k in PROOF_KINDS and k in tuple(kinds) for k in proof) and type(lapses) is bool):
        return "proof"
    return None


def _edits(a: str, b: str, most: int) -> int:
    """Edit distance, stopping once it passes most."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > most:
            return most + 1
        prev = cur
    return prev[-1]


def _minutes_since(then, now) -> float:
    a = datetime.fromisoformat(str(then).rstrip("Z"))
    b = datetime.fromisoformat(str(now).rstrip("Z"))
    return (b - a).total_seconds() / 60
