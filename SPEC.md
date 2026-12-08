# Belong — prototype spec (v0.1)

Belong connects two people (dating or functional needs) through AI agents and a
**locked room**. The product promise is privacy between users: nobody can see your profile,
find you or learn anything about you until you're a two-way match, and private details can
improve a match without ever being shown to another person. Belong itself can access the data
people give it, to run and improve the service (TRUST.md, "What Belong can see"); that is stated
plainly, never a selling point. Both agents are open source so anyone can check the promise.

This file is the handoff from the design canvas to the build. Put it in the repo
root (and/or copy the key rules into `CLAUDE.md`) so every coding session starts
from the same understanding.

---

## 1. Priorities (from Jad, in order)

1. **Privacy between users** (nobody learns anything about anyone, or finds them, without a two-way match)
2. **No spam, no fakes**: every account comes through a gated door, a match always shows whether the other
   person is verified, nobody can claim to be, and a listing can ask for verified people only (§2)
3. **Efficiency**

When two goals conflict, the higher one wins.

## 2. The system in one paragraph

Each person has an account, verified or not (below). Every account has three facts: whether it is verified, its
age band and its gender (sign-up asks the first name, a birthday of someone 18 to 99 and Male, Female or Other, kept as
`man`, `woman` or `nonbinary`; every page, phone, message and agent shows them as Female, Male and Other, and a dating
listing's "Interested in" the same, with Anyone for all three: `schema.GENDER_LABELS`). These are account facts: no agent ever asks for them, and a listing that
carries the gender detail takes it from the account; no open detail may state a gender, and signing in again
never changes them. The birthday is a private account fact: only the age band worked out from it is ever shown
(`schema.age_band_on`: the band of their age on 31 December last year, the same for everyone born in one year, so bands
move for everyone on 1 January and never on a birthday, whose month and day the change would give away), and the age
they turn this year (`schema.age_facts`, `Person.age_years`, kept hidden) is used only to check a stated dating age
range (§5, TRUST.md #172). Both are worked out for the year of the board's one clock (real time for real accounts; the
demo's clock in the demo, never behind the real year) and move when it does (`DemoSession.refresh_age_bands`: a moved band through the Warden's
re-check of every live listing, an age alone in the Warden's one yearly batch, `Warden.ages_changed`; an account kept
from before birthdays adds its own once, `DemoSession.set_birthday`); the birthday itself is never on a listing, never
sent to an agent or the Matchmaker, and only its own person's phone shows it (TRUST.md #137). Each person has an AI
agent (their own if Belong-certified, or one Belong provides). The agent helps the
person write an **intent** in plain text and a **listing** of details, each marked
hidden or shown. The listing enters the locked room through the **Warden agent's**
entry check. Inside, the **Matchmaker agent** reads everything on the
**Marketboard**, narrows the field, and proposes pairs where *both* intents are met.
Nothing the Matchmaker agent sees ever leaves the room. Proposals go out only
through the Warden agent's exit check, which strips anything not marked shown.
Both people must say yes before they are introduced.

### Accounts and doors (`belong/doors.py`, `belong/clients.py`)

Nobody needs an ID check to use Belong, dating included. Every new account is opened through one **door**
(`schema.SIGN_UP_DOORS`), whichever app or AI the person comes from, on Belong's own pages after **Continue with Google**: a weak gate whose key
bounds how many accounts one actor can make. The door is kept on the account (`Person.door`, on the account's record,
which the board keeps with each listing and the Warden's entry check reads), and never shown to anyone, never on a
listing, never in an output or a request to the Matchmaker AI. The Matchmaker can read it on the board, as it can every
account fact; it never decides anything with it:

| Door | Who uses it | What it costs, and its key |
|---|---|---|
| `sms` | Everyone: the app and Belong's sign-in page for a person's own AI | A code by text message, checked once. Belong keeps only a keyed hash of the number, never the number, in one form ("+" and the country code, or 00 for the "+"; anything needing a guess refused); one account per number; codes limited per number (whoever asks, always more than one phone may ask for) and per phone a day, wrong codes too; a code waits per number and asker. A number is never a way to sign in. |

`schema.DOORS` also keeps `known_client` and `proof_of_work`, the ways accounts were opened before, so those accounts
still enter; neither opens an account now. The compute puzzle (`doors.ProofOfWork`, hashcash: a challenge Belong signs,
a counter so that sha256(challenge + ":" + counter) starts with that many zero bits, each solved challenge taken once,
difficulty `pow_bits`) stays for the check an AI that isn't a known one will pay before each new listing.

Through a door the birthday and gender are **stated**, not checked: account facts exactly as the ID check's would be
(held to every listing by the Warden, never asked again), only unverified. Signing up with a birthday that isn't a
real date, is in the future, or makes someone under 18 or over 99 today
or without one of the three genders is refused before the door's proof is used up. The demo's sign-up form can
also open an account straight through the ID check (`schema.ID_CHECK`), which only a verified person has passed.

Simulated in the demo: no text message is sent (the phone shows the code, labeled "Demo only: no text message is
sent"), no payment is taken and no document is read. The compute puzzle and every limit are real.

### Your own AI (`belong/oauth.py`, `belong/jws.py`, `belong/cimd.py`, `belong/clients.py`)

A person can add Belong to their own AI as a connector (MCP, `https://NAME/mcp`). Belong is the OAuth 2.1
authorization server, one issuer per name the server answers to (`BELONG_HOSTS`; plain http only on this computer):
protected resource and authorization server metadata, client metadata documents (fetched under `cimd.py`'s rules: https,
a public address, no redirects, 8 KB, 2 seconds) or stateless dynamic registrations, PKCE with S256 only, exact sign-in
addresses, `iss` on every return. The AI sends the person to Belong's page (`/oauth/authorize`): they sign in with
Google, a passkey, their email and password (if their account has one) or this browser's session, or sign up with
**Continue with Google**, then first name, birthday, gender, username, and a compute puzzle solved in the
browser (or with `BELONG_VERIFY=on` a phone number confirmed once by a code instead; accounts opened there have caps of their own, `ai_accounts_per_hour`, `ai_accounts_max`), see what the AI may
do, and press Connect. Codes last 60 seconds, once; access tokens 15 minutes, never stored, checked against the
connection and address on every call; renewal tokens kept only as hashes, rotated on every use, any reuse disconnects;
a connection ends after 90 days unused or a year. A connection is **known** (`clients.KNOWN_AIS`, from each company's
own documentation) when its client is a known AI's signing document (none listed yet) and every token request carries
an assertion signed with that company's published key (`jws.verify`), or when its sign-in returns to that AI's own
address and every token request comes from inside that company's own published egress ranges (`oauth.from_egress`,
the caller's address as the server reads it); a renewal from outside makes it unknown for good. Settings, Connected AIs lists the
account's own connections, each with Disconnect. A live connection keeps an account reachable; one a token event leaves
with no way in waits 30 days. What the AI can do with a connection is §6.4. TRUST.md #1, #67, #107 to #119.

### Verification (the Belong Verified Account)

**Verified** means the account passed a third-party ID check: Stripe Identity (a document and a matching live selfie,
on Stripe's own page) when the server runs with Stripe keys, in Stripe's sandbox only (`belong/payments.py`,
`belong/stripe_api.py`); simulated without them. It costs the check's price, $3 on Free (`plans`
"verification_fee_usd", through Stripe Checkout, card only, in US dollars), and is included with Monthly. One paid fee
(or one Monthly) covers one Stripe Identity session, reused across tries (`id_check_tries` failed tries, 3 by default;
at most 5 sessions an account a day). The check gives Belong only three facts: verified, birthday and gender. Belong
reads only the date of birth (kept as the account's birthday, which only ever gives its age band; 18 or over), the sex
on the document and its number, country and type (`payments.facts_from_report`), keeps the birthday, the age band, the
gender and a keyed hash of the document, and, only while the account stays verified by the ID check, the document's
issuing country as an ISO 3166-1 alpha-2 code, used only for a public badge application's country step (§ "What a badge
may stand for"), and has Stripe redact
the session. When the document gives no sex, the person chooses their gender at that moment, and it is kept as stated
(`gender_stated`), never filled in by a webhook. A new account can sign up straight through the ID check: what it typed
waits in memory, bound to its browser's own cookie, and only that browser opens the account once the check passes. Its age band and
gender replace the stated ones; if they differ, every live listing is re-checked by the Warden with them
(`Warden.recheck_account`: receipted, never held back by the daily update limit, the same once per change of facts),
its introductions reissued, and a reissue that no longer fits is reduced; a listing the Warden refuses with the new
facts comes off the board, its draft kept. One verified account per identity document (a keyed hash of it): a second
account with the same document is refused verification, and a deleted account's document stays held for 30 days
(`id_holds`). Only Stripe's own word verifies or upgrades an account, once: a signed webhook whose object Belong
fetches back, or the return page's own same-origin check for an account its browser is signed in to (TRUST.md #120,
#121). Verification is never taken away by a plan ending; Belong
staff can remove it by hand (below, "Belong staff's person tools"), which the person sees in their receipts.

Every view of a match shows whether the other person is verified, in the Warden's words only ("Verified" or "Not
verified", §7), and nobody can write "verified", "KYC", "ID checked" or the badge's words into anything shown, their
first name included (§4).

### Plans and the admin panel (`belong/plans.py`, `belong/usage.py`)

**Plans** are on the account, never on the person on the board, never in anything sent to anyone else; a phone
sees only its own. **Free** gives all of a person's agents (listing agents, the main agent, Your info's chat, and the
turns the app starts itself) one daily allowance of tokens (default 1,000,000; the model's own usage counts, prompt
text read from the provider's cache at a tenth; the rule-based agent's turns, and an answer with no usage, count by
estimate, characters / 4): a notice once at 90%, in
fixed words with a way to subscribe, and a pause until the next day at 100%, while matching, answering matches,
messages and settings carry on; where the app would ask a paused agent to reword, the phone's own "Change these
too?" panel offers it instead. Verification is optional, $3. **Monthly** ($9 a month, through Stripe Checkout with
Stripe keys, its state from Stripe's webhooks and the return check; simulated without them) includes
the ID check (subscribing starts it with no fee) and has a high daily cap for extreme cases only (default 2,000,000
tokens), with the same notice. Going back to Free keeps verification.

The **admin panel** (Belong staff's page, `/staff` on the account site, staff accounts alone) changes every number in
`plans.NUMBERS` (the allowances, the notice point, the prices, the compute puzzle's difficulty and lifetime, the
text-message limits) only within its fixed range, all checked or none changed; each change is a receipt in the
hash-chained log with no content (`admin_setting`). It shows counts only: accounts by door, by plan, verified or
not, never a name or a person. `python3 -m belong serve` keeps the numbers in `out/admin.json` (git-ignored); tests
keep them in memory.

**Belong staff's person tools** (`belong/admin_people.py`, the People card on the account site's `/staff`; TRUST.md
#103 to #105 and #126) are for accounts marked as staff on the server alone (`python3 -m belong staff add <username>`;
no web route or field sets it). A staff account signs in like any account; its session reaches the tools when it was
made less than 8 hours ago and last used them within 30 minutes; anyone else gets "no such page". Staff can:
- **search** by part of a username (2 to 20 letters, digits or _, case ignored, _ only ever itself): at most 20
  usernames, and whether more match;
- **open** one account by its exact username: one card with exactly its username, first name, door, plan, verified or
  not and how (by the ID check or by Belong staff), age band and gender (stated or checked), today's token use (since
  the server started) and its daily allowance (`Warden.exit_admin_person`). Never its listings, matches, hidden
  details, badges, messages, connected AIs, phone number, channel address or account id;
- **verify it by hand** (`DemoSession.staff_verify`): matches see the same "Verified" as after the ID check, inside
  Belong it is kept as verified by Belong staff, and its stated age band and gender become checked unchanged; it goes
  through the same path as the ID check (`_become_verified`: every live listing re-checked by the Warden,
  introductions reissued). No phone or connected AI can ask for it: `get_verified` takes only the paid check or
  Monthly's;
- **remove verification** (`remove_verification`), by hand only, through the Warden (`Warden.verification_removed`):
  matches see "Not verified" from then on, and a yes to a match between listings that ask for verified people only
  counts only while that still holds. One the ID check gave needs an explicit confirmation; one opened through the ID
  check itself can't lose it (the Warden lets such an account in only verified). The document stays bound to it;
- **set its own daily allowance on Free** (`set_own_limit`), higher, lower or 0 (its agents paused, in their own fixed
  words, `plans.NOTICE[("free", "held")]`), or back to Free's: kept on the account (never one of the facts a phone's
  save writes), so it survives restarts; the 90% notice and the pause use it, and the person sees it on their Plan
  screen. Monthly keeps its own cap, so subscribing lifts a 0.
Verify, remove and set are each a receipt in the public log with no content, and the person's own receipts and main
agent's chat say what Belong staff did and when (handed over at their next sign-in if no phone holds the account).
Each search (its number of results only, never the text) and each open is a receipt too, but not on the person's
phone. Searches are capped at 30 a minute and 300 an hour per session and 1,000 a day across all staff; opens at 120
an hour per session and 300 a day; actions at 30 or 60 an hour. Every card and search reply is audited (leaks A18).

**What the prices pay for:** $3 is what the ID check costs; Monthly pays for heavier use of Belong's agents, whose
model calls cost money. Free's allowance keeps everyday use free.

### Signing in (`belong/accounts.py`, `belong/signin.py`, `belong/google_signin.py`)

**Real accounts live on the account site** (app.belong.one; TRUST.md #123 to #130), a session of their own with no
synthetic people, matched by the Matchmaker AI through the same Warden checks as the demo (each person's own agent is OpenAI's model when the server has
`OPENAI_API_KEY`, else the rules: TRUST.md #132); simulation runs and tests keep theirs in memory (the two-phone demo is retired).
People sign up on the website's Sign in page (belong.one/signin.html, which calls the account site's `/auth/...`
routes from its exact origin) or on the sign-in page their own AI opens, with **Continue with Google** alone (OpenID
Connect with PKCE, state and nonce; only a keyed hash of Google's id is kept, and Google's verified address becomes the
sign-in name unless another account has it), then first name, username, birthday (18+) and gender, and a compute
puzzle solved in the browser (with `BELONG_VERIFY=on`, a phone number confirmed once by a code instead). An email
address and a password open no account (`server.auth_signup` refuses anything without a pending Google sign-in), and
without Google configured the pages say signing up isn't available. They sign in later with Google, a passkey (relying
party belong.one, so the website and the app share it) or, if their account has one, their email and password (after a
small puzzle: "Confirm you're a person"); the account page can add a password or a passkey. A password is kept only
as scrypt over HMAC-SHA256 with the account key; wrong tries are capped per address and connection, and every wrong
answer reads the same. There is no reset or confirmation by email. The account page (`/` on the account site) shows the
account's name, username, sign-in email, password, passkeys, connected AIs, plan and badges, and changes them; logging
out never deletes an account. Belong staff are accounts marked on the server alone (`python3 -m belong staff`). The
phone-label sessions below are the demo's.

`python3 -m belong serve` keeps **accounts** between restarts in one SQLite database (`BELONG_DB`, else
`out/belong.db`; folder 0700, files 0600), opened by the server alone: the first name, birthday, age band, gender, door,
verified or not, plan, settings and any address confirmed while the message channel ran (kept as it was), with the number and identity document as
keyed hashes, and the person's connected AIs (renewal tokens only as hashes) (`BELONG_ACCOUNT_KEY`, kept apart from the database; a local server makes `out/account.key`). A session of real accounts
also keeps each account's listings (live and draft, their chats and choices), Your info, the main agent's chat, today's
usage and the Warden's daily limits on it, saved as each change happens and put back through the Warden on start
(`Warden.restore_board`, `DemoSession._restore_people`), and its matches (each issued again by the Warden from the board
as it was put back: `Warden.restore_introduction`), answers, messages and chat links (as hashes). The leak audit reads
what is kept with its own SQL (`leaks.kept_state_problems`): every match issued again against what the store held at the
start and the board as it is now (A36), every kept row's columns, shape, owner and words (messages only of connected
pairs, no hidden detail in another account's row, no sign-in secret, nothing of a deleted account, no board version
restoring it doesn't need: A37), and the whole kept receipt log from the genesis hash (A38). Each server has its own
database: the online server holds the only real accounts, a local one test accounts only.

A sign-up signs that **browser** in: a random token in an HttpOnly, SameSite=Strict cookie per phone label (A, B,
and c1, c2, ... for accounts opened on an AI's sign-in page; `__Host-` and Secure over https), of which only the SHA-256 is kept, for
30 days from the last visit and at most 180 days (admin numbers `session_days`, `session_max_days`). Log out ends that
session, "Log out of every device" all of them (and disconnects the account's AIs), and an account nobody can sign back
into (no session, passkey, password, Google or live connection of an AI; an address kept from the retired message channel is none) is deleted. Delete account removes the account, its sessions and passkeys, and withdraws every
listing through the Warden. A phone link is never a key: the web app acts only on the signed-in account's own slot, no server reply carries a
presenter's view (the session's own `DemoSession.presenter_view` filters one browser's view, for tests and the probe).
Only Belong's own
pages may act (host allowlist `BELONG_HOSTS`, Sec-Fetch-Site or Origin checked), and new accounts are capped an hour,
in all (`accounts_per_hour`, `accounts_max`) and per connection. Without a store (tests) the
demo keeps phones A and B in memory as before. TRUST.md #75 to #83.

### Passkeys (`belong/passkeys.py`)

A signed-in account adds **passkeys** (WebAuthn) in Settings, and any browser signs in to it with one on phone A or B
(`/api/passkey/...`: `register`, `signin` and `confirm`, each `options` then `finish`, plus `rename` and `remove`).
Belong asks for no attestation and keeps only the credential id, the public key (normalized), its key type and
algorithm (ES256, RS256, EdDSA), the counter, the days it was added and last used, and the person's own name for it;
the passkey's user name is "Belong account". User verification is required. The site's address (rpId) is the allowed
name the request came to, never an IP address, over https or at localhost. Challenges (`accounts.Challenges`) are in
memory, one-time, two minutes, bound to the browser (before sign-in) or the session, at most 1,000 at once. A sign-in
uses the stored algorithm, needs the user handle, and its counter must move forward (a compare-and-set in the store).
Once an account has a passkey, adding another, removing one or deleting the account needs a fresh confirmation with
one (five minutes, that session only), and each change is written in the main chat. Answers are read by a strict CBOR
decoder in plain Python; signatures are verified with the `cryptography` package, imported only when needed, and
without it the passkey endpoints answer 503. TRUST.md #79.

**On the phone** (the web app, `belong/web/app.js`, and the website's account page). With kept accounts a phone's state carries `signin` (whether passkeys work
on this server and address, and on an account's phone its own passkeys and whether it just confirmed). A browser that
signed up stays signed in after a reload or a restart. The sign-in screen offers "Sign in with a passkey" above
"Create your account"; Settings lists the account's passkeys (name, added, last used; rename, remove, add), "Log out
of every device" and Delete account, each with its consequences said first, and where passkeys can't work it says why
(no `cryptography` package, or not https or localhost). Steps that need the passkey again start with a confirmation.
Log out says first when it would delete the account (no passkey, no password or Google). Without kept accounts (tests)
none of this shows and Log out only leaves the phone. On the VM the database is
`/var/lib/belong/belong.db` and its key is in the root-only `/etc/belong/env`, made once by `deploy/setup.sh`; a local
server keeps its own throwaway `out/belong.db`.

### Usernames (`belong/usernames.py`)

Every kept account has a **username**: letters A-Z and a-z, digits and _, 3 to 20 characters, capitals kept as typed,
unique ignoring case (the account store's `username_key`, a unique index). It is chosen at sign-up on every door (the
app's text message and ID check, and an AI's sign-in page), checked before the door's proof is used: its
shape, then one sentence ("That username isn't available.") for a name in use or held back, a reserved name (Belong's
names and staff roles, read through look-alikes, digits for letters, spaced and doubled letters), a shape of one of
Belong's ids or a run of 7 or more digits, or a word that isn't allowed. While it is typed the page asks
`/api/username/check` (bound to one of the browser's phones or a live sign-up link; Belong's sign-in page for an AI has its own step under the same limit), which
answers only "available", "not_available" or "invalid" (the shape), rate-limited per address (IPv6 by /64) and
browser. **Only the person sees it**: it is read from the store only for the account's own phone
(`server.Browser.phone_view`: `username`, `username_needed`, `username_next_change`), never kept in a session's state,
a listing, the board, a receipt, the presenter's log or anything sent to an agent or the Matchmaker's AI.
Settings shows it with "Change": at most one change every 30 days (the first pick isn't one); the old name is held
back 30 days for that account alone to take back (a take-back isn't a change), and a deleted account's for nobody, as
keyed hashes (`username_holds`). A change is written in the main chat. A kept account made before usernames opens on
"Choose your username" each time until it saves one. Signing in can name the username ("Use your username"): the
passkey options are the same as without it (no credential hint), and only a passkey of that account signs in; never a
password. Store-less sessions (tests) check a username and keep none. Simulated people have
none. TRUST.md #98, #99, #101, #102.

### Words that aren't allowed (`belong/banned.py`)

One published list (`banned_words.txt`, encoded so it doesn't sit in clear) of slurs, sexual and violent abuse words and
hate numbers, read by one normalizer: case, accents, other scripts' look-alike letters, digits and symbols for letters,
runs of a letter; short entries match only a whole word (with 1, ! and | tried as i and l), long ones inside a word but
never across two, numbers only as a whole run of digits. Usernames and first names are checked for all three kinds;
badge names, descriptions and issuer names for slurs and hate numbers only. First names are checked when new or changed
(sign-up, a rename: also plain words, no markup), and the Warden refuses a listing whose first name is new or changed
and holds such a word; an unchanged name is never judged again, so adding a word never takes a listing off the board.
The refusal never repeats the text. Belong staff add words from their page (`/staff/api/banned`), never one that
would refuse a word, a name or two adjacent words of the ordinary sample (`ordinary_words.txt`, and the full English
word list in `tests/data/`); additions are kept with the admin numbers (`out/admin.json`), shown masked, receipted
(`admin_banned_word`, no word), and their count and digest are published in the policy (`banned_extra`). Words people
use for themselves or their community are never entries. TRUST.md #100.

### Badges (`belong/badges.py`)

A **private badge** is something an organization, group or developer issues and a person holds: it says what they are,
and a listing can ask for it (holders only, §5). Built: the store, invites, the batches, holders only, the badge
dashboard and the phone's screens for badges (the product: site content, BADGES.md). A badge has a random 7-digit number
(never reused: a deleted badge keeps a number-only row), a name (at most 40 characters), a description (200) and the
organization name its issuer typed (60; never the issuer's own first name), all held to the rules for what people write
and to none of Belong's, the Warden's or the ID check's words however spelled (`badge_text_problems`, `folded`). They
live in the account store's database: the issuer only as a keyed hash of its account id, invite codes only as keyed
hashes, holdings only as a keyed hash of the badge number and the account id (so one person's badges can't be joined
to each other from a copy of the database), and only the latest floored holder count (`floor_count`: "Fewer than 5",
then steps of 5, 10, 100). An issuer reaches only its own badges and can't hold one. Invites: 10 symbols of Crockford
base32, optionally single use, with a use limit or an expiry day, switchable off and replaceable; every failure reads
"That code doesn't work." and is capped (`Attempts`). Holding changes are batched (`BadgeBook.tick` every 15 minutes:
accepts, leaves, confirmations of new wording; `daily` at 04:00 UTC: an issuer's removals by invite, ends and end days,
edits pausing older holdings until confirmed, then the count snapshot); Belong's revoke and an issuer's account deletion
apply at once; deleting a holder's account deletes its holdings. The board never carries a badge: each session makes an
opaque token per badge (`token`), and `Person.held` carries the tokens and days the person holds, put on the board only
by the Warden in its batches (`Warden.held_changed`, one `held_changed` receipt per batch). TRUST.md #84 to #97.

**The badge dashboard** (`/badges` on the account site with `GET`/`POST /me/badges`; `belong/web/badges.html` and `badges.js`; `DemoSession.badge_dashboard`, `badge_issue`;
the account page's "Issue badges" opens it): for one of the browser's own signed-in accounts, which must be Verified
(on Monthly while the ID check is off) and reachable by a passkey, a password, Google or an address confirmed while the message channel ran
(`badge_issuer`; else it says what to do first), and which can't take off its last one while it issues a live badge
(`badges_keep_reach`). Create badges (name, issuer name, description,
an optional end day), edit their wording (pausing every holding until its holder keeps it, at most 3 edits a month), end
one, and per badge make invites (a label of the issuer's own, single use or a use limit or neither, an optional expiry
day), switch them off and on, replace their code, and remove whoever holds the badge through one. A new code is in the
reply once, as a code and a link (`<origin>/#badge=CODE`). Every reply passes `Warden.exit_badge_counts` and is audited
(A16): counts only floored from the daily snapshot, never an account.

**On the account** (`/me/badge/preview`, `accept`, `decline`, `leave`, `confirm`: the actions `badge_preview`,
`badge_accept`, `badge_decline`, `badge_leave`, `badge_confirm`; the phone's state's `badges`; the web app doesn't
draw private badges yet, and the retired demo phone did): an invite link or a code opens the accept
screen (the badge as `Warden.exit_badge_offer` lets it out, then the fixed disclosures); opening and declining record
nothing. The Badges page lists the person's own badges with their state and Leave (and Keep or Leave after an issuer's
edit), and notices of badges no longer held (kept in the badge store by the holding's keyed hash when it was deleted,
`BadgeBook.notices_of`, so they reach someone signed out at the time). A listing's gear has "Holders only": one of the person's badges that counts
now, or anyone (a listing's state carries `holders_only` and `holders_only_lost`). A match first issued through a
holders-only listing carries `held` on the phone (`DemoSession._held_line`): "You matched through
a holders-only listing: you both hold" the badge's number and name, from the reader's own live holding in the wording
they agreed to, or only the first part while theirs is paused, leaving or gone; `held` is null on every other match.
A simulated person
taken over keeps their listing's requirement, mapped back from its token. Only an account on Belong's app holds badges
in this step. Belong revokes a whole badge from `/staff` (`/staff/api/badges`: counts, find by number, revoke
after a confirmation).

**The demo's seeded badge** (`BadgeBook.seed_demo`, `seeded_invite`, `DemoSession._seed_badge`, `DEMO_BADGE`): one per
database, with no issuer account, held by about one simulated person in eight (`seeded_held`: `Person.held` only, with a
token keyed from the seed, settled 30 days before the board starts; no simulated listing asks for it, so matching is
unchanged; `sim.run` seeds the same). Its one invite gets a new code each time a simulation starts, read only by tests and runs. Once Belong revokes it, it is never made again in that database.

### The web app (app.belong.one; `belong/web/app.html`, `server.py`'s `/me/phone` and `/me/do`)

Signed in, app.belong.one/ is the web app; the account page is the website's (belong.one/account.html, the menus' Account item), its data from the app. Sign-in
(belong.one/signin.html, Google, a passkey) lands on `/`. It runs on the real accounts' session only (real time:
TRUST.md #131) and does exactly what a person's own phone can, for their own account (TRUST.md #134):

- **Reads** `GET /me/phone[?light=1]`: the account's own `phone_state`, without `holder`, through
  `Warden.exit_app_view`, with a version (an unchanged one skips a redraw). `light=1` (a hidden tab) has no effects.
- **Acts** through `POST /me/do/<action>`, only `server.APP_PHONE_ACTIONS`, the slot always the signed-in account's;
  the reply is the new view.
- **A chat in its own window**: a connection's chat drawn in its card in the main chat has a pop-out icon button in its
  header ("Open chat in a new window") that opens `/chat/<id>` in a popup sized for a chat (its plain link when a
  popup is blocked). That route is the same page, signed in only and only for a connection on the account's own phone
  (anything else answers as an unknown route does); it shows just that chat, from the same view, polled like the main
  page, with its own Send (TRUST.md #134).
- **Never down because of one entry** (TRUST.md #152): a person's main chat keeps only entries the exit check passes,
  each checked once as it is added (`warden.app_chat_entry`, `demo._MainChat`); one that fails is kept as the Warden's
  fixed line "Something here couldn't be shown." with no cards. A view Belong still refuses (500) leaves the page on its
  last good view, says so once in fixed words, and keeps reading.
- **Layout** (desktop): a thin rail with the "Belong." and "Found." tabs; the listings column; one listing frame with its
  Matches and its Listing profile; the Concierge beneath (pinned, floating or minimized). Phone-sized windows get the
  phone's own layout. Menu: Profile (the main profile, Your info, with the Concierge), Settings, Account, Receipts,
  Tour, Log out. Light and dark themes from the design system's tokens.
- **Profile icon** (Settings, "Profile icon"): the person's own round button and user chip draw their initial in one of
  fifteen fixed styles (`schema.AVATAR_STYLES`: coral, the default, mint, ink, cream, split, rings, ember, peach, forest, seafoam, sand, slate, dusk, stripes, azure), chosen from a radio
  group of swatches and applied at once through the one action `set_avatar` (anything off the list is refused, nothing
  kept). It is kept with the account's settings in the store (`DemoSession.set_avatar`, `_facts`, `seat`), never one of
  the switches, and shown only to the person (`phone_state["avatar"]`): never on the board, a listing, a match, another
  phone, an agent's context or a connected AI's tools (TRUST.md #138).
- **The Concierge** is the person's main agent (§6.2) in one chat: every message carries what is open (`context`:
  "me" for their profile, "new" for a new listing, one of their listing ids, or none), and its log merges the main
  chat with each listing's own by `chat_seq` (a listing agent's reply to a relayed turn is marked `via: "main"`). A new
  listing joins the listings column once it has its profile; until then the page follows any draft a Concierge reply
  starts, whatever was open, and keeps it while they look at another tab. "Start a listing" on a suggestion makes it
  ask first (`suggest_ask`), and only the next turn answers it. The first time the web app opens after the person's own
  AI made listings, it says once that it can look after them; an empty account is asked for its first listing
  (`app_opened`), which replaces the sign-up greeting as the chat's one opening. A connected AI is told only that
  the person also uses the Concierge (warden.AI_APP_NOTE; TRUST.md #133).
- **The main profile** is Your info (§6.1): a new listing's profile is filled from it, only with what bears on that
  listing (the rules agent takes where they are as a whole, only when the draft has no place); editing a listing
  changes only that listing. What a listing's chat heard them say about themselves goes on that listing as a shown
  open detail about them, on every kind of listing, dating too (hidden if they asked; one tap hides it; the agent is
  told to put a sensitive one only in its hidden built-in detail, and the fixed rule refuses a shown detail carrying a
  word on the published sensitive list), and is only suggested for Your info (§6.1), never added there by itself;
  deleting the listing takes its suggestions with it.
- **Each person's own agent** is OpenAI's model when the server has `OPENAI_API_KEY` (else the rules); it is sent what
  that person is shown and their own hidden details, never another person's hidden data (TRUST.md #132).
- **Start matching waits for what the agent still asks.** One rule decides when a draft can start, for any kind
  (`agent.still_needs`, behind `agent.ready`, `DemoSession._ready` and `_has_profile`, the main agent's
  `start_matching`, the person's own AI's `still_needed` and `Tools._start_needs`, and the phone's `canSave` and
  checklist in app.js): what it's for, where unless it can meet online, and no questions left from its agent. Whether
  the agent knows enough to find the right people for this request is the agent's own judgment, per request, never a
  list in code: every `update_listing` save carries `ask_first`, what it still needs to ask the person before matching
  (a broad request such as a kind and a city alone could fit thousands of people), at most `schema.ASK_FIRST_MAX`
  short plain questions held to `schema.text_problems` (`agent_llm.ask_first_problems`), kept on the person's own draft
  (`schema.ASK_FIRST`, never shown to anyone else). While it isn't empty the draft needs `schema.NEED_ANSWERS`, so
  Start matching isn't offered and a new listing's profile doesn't appear; each save tells the agent so and to ask its
  questions in the same reply (`agent_llm._summary`; a turn that ends without words asks them itself,
  `agent_llm.quiet_reply`'s `SAVED_ASKS`). It empties the list once the person answered, or said it doesn't matter,
  anyone or anything is fine, or to start anyway. The phone shows the questions (app.js `askFirstHtml`, in the chat
  too while there is no profile yet) with "Finish later", which keeps the draft as it is and takes the person back to
  their listings, where a begun draft with no profile yet is listed like any other and opens its chat again (app.js
  `begunDraft`, `finishLater`, `continueDraft`), and "Cancel listing", which deletes it (`DemoSession.delete_listing`);
  going on without answering is said to their agent in the chat, or to the main agent: telling it to go ahead
  or start, when the questions are all a draft still needs, makes its `start_matching` call `DemoSession.skip_questions`
  before putting the button on screen, only for questions put before the person, in the main chat or on their screen,
  never ones asked that same turn (`DemoSession._main_start_matching`, `shown_on_screen`). `DemoSession.skip_questions` stays an action of its
  own (the only writer of the chat's line "You skipped your agent's questions."; a call naming questions since
  replaced skips nothing and says so), which the phone no longer calls. A live listing's Save changes never waits for them (`agent.save_needs`, the one
  rule for that button on the phone, the main agent and the person's own AI: a live listing needs only someone to meet
  on dating). A save that leaves it out keeps the draft's own; the offline rules agent asks nothing this way. A
  built-in wish (who they'd like to meet, those people's ages) is kept only when the person said it
  (`agent.ground_built_in_wishes`, §5): never one the agent filled in while still asking. It stays when the draft the
  turn began from, or an earlier save of the same turn, already had it; when the few words the agent quotes for it are
  all the person's own and say something (never one- or two-letter words alone); or when matching's own reading of
  their words says it. Whether the quoted words mean the wish is the agent's judgment; code checks only that they are
  theirs.
- **Changes on a listing's profile are held until Save** (TRUST.md #34). A detail's sheet closed or the editor done
  holds the change on the page (`ui.edits`, any number, in any parts) and draws the profile as edited at once
  (`applyEdits`: `canSave`, the checklist and the agent's questions read the draft as edited). Two don't wait: a hide
  goes onto the draft at once (`sendHides`, and again before a message to the agent), and a change of the kind of match
  is kept on its own (`keepKinds`, through `save_draft`) so the new kind's details are on screen before Save;
  `save_profile` refuses a kind change. Save changes, or Start matching for a draft, is on as soon as something is held
  (subject only to `canSave`) and sends everything in one `save_profile`: shown or hidden first (`set_visibility`), the
  rest kept as `keep_change` keeps a change (`_keep`, every Save draft check, on the draft as it now is). If the model
  agent has other parts to bring in line (`_brings_in_line`), it is told once and the listing goes to the Warden's entry
  check when its turn ends (`_finish_save`: answered "updating", the phone shows "Saving your changes" from `saving`);
  otherwise it goes now (`submit`) and then the phone's "Change these too?" offers, which go live as they are tapped while
  nothing else is unsaved (`answer_offers`; a connected AI's answer stays on the draft). A save that fails, or that the Warden refuses at once ("refused"), changes
  nothing and tells nobody. A change made while a save is on its way is compared with what it will leave (`landed`). A
  quiet ghost "Discard changes" lets held changes go (focus stays on the profile); held changes live on that page only,
  so leaving or reloading with some asks first (`beforeunload`).
- **The tour** runs in the browser on fixed sample data (`belong/web/tour/tour.json`) and fixed narration
  (`belong/web/tour/voice/*.mp3`), saves and sends nothing, and leaves for the person's own empty dashboard.

## 3. Roles

| Role | Where it runs | Can read | Can write / output |
|---|---|---|---|
| Person | App | Their own data, their matches | Intent, listing, yes/no |
| Personal agent (A, B…) | Outside the room | Its person's data; the shared list of details in use (§6) | Drafts intent + listing (person approves); relays follow-up answers |
| KYC provider | Third party (Stripe Identity in its sandbox with Stripe keys, else simulated), only for people who choose to get verified | ID documents | `verified: bool`, `age_band`, `gender` only |
| Text-message provider | Third party (simulated: nothing is sent) | The phone number and the code it delivers | Nothing to Belong; Belong keeps a keyed hash of the number |
| The person's own AI | The person's AI front end (Claude, ChatGPT or another), connected through Belong's sign-in page (§6.4) | What the person writes there; through its tools, what the person's own phone shows | Tool calls for that one account, each what the person's own tap could do |
| Payment provider | Third party (Stripe Checkout in its sandbox with Stripe keys, else simulated; nothing real is charged) | Payment details | That a payment went through; nothing reaches the board |
| Warden agent | Boundary (entry + exit) | Inputs at entry, proposals at exit, the Marketboard (to build the shared list) | Accept/reject; sanitized outputs; the shared list; tamper-proof check receipts (no content) |
| Matchmaker agent | Inside the room | Everything on the Marketboard | Proposals (internal only); fixed-menu follow-up questions; with the Matchmaker AI, requests to its judge |
| Matchmaker AI (judge) | OpenAI's API (the demo's profiles are synthetic), treated as hostile | Per pair the hard rules allow: both listings' shown details and descriptions, names, ids and hidden texts taken out, under request-local labels | Verdicts to the Matchmaker only (match / close / no each way, a fit, listings that seem to hunt one person), read strictly |
| Marketboard | Inside the room | — | Stores listings; nothing on it acts |

**Separation rule:** the agent that sees everything (Matchmaker) has no path out;
the agent that controls the exit (Warden) never decides who matches.

**The Matchmaker AI (hybrid, `matching/hybrid.py`).** The rules narrow and keep everything hard and exact
(how and where, the same kind, dating's genders and ages, wishes on same-named details, a strict listing's
every wish, a person's own listings never paired, daily limits, the close-match and question opt-ins); a judge
injected from outside `matching/` (plain data in, plain data out) judges the fuzzy part of each pair that passes
them; the result is the same Proposal contract, reasons and refs from the rules' code, hidden fields only
through the crowd-gated bonus, and the Warden checks it as before. What the judge receives is a fixed rule: shown
fields (a ShownView) and the description, with every first name, id and hidden text of anyone taken out, never
a hidden field, under labels of that request; every request goes only once the Warden's check passes it against
the board as it is then (`warden.exit_judge_request`), and is kept and audited again (`leaks.py`, A8). Its answer is
read strictly. The judge is a model over OpenAI's API (`matchmaker_openai.py`, the Chat Completions format, so a
self-hosted OpenAI-compatible server can replace it by settings only), treated as hostile (TRUST.md #39 to #44).
The demo runs it on synthetic and test profiles.

**The person's own changes:** a change the person makes to their listing themselves is theirs. Their
agent is told what changed, from what to what, and may update only the other parts that still say a
word they replaced, by one fixed rule (`agent.keep_edit`: their change keeps its value, a part brought in
line uses only words it had and their new wording, shown or hidden stays as it was, a hidden detail's words
never go into a shown part, in any form); its update is made on the draft as it is when it finishes, and
checked against what is shown then. The related topics are the agent's own reading of what the listing is
about, so when what it is about changes (the headline, seeking, offering or description, nothing hidden),
the agent writes the topics again, only with words a match can already see on the profile, in any form,
and never with all the words of a hidden value together in one topic (`agent.rereads`). A
change made on an older copy (while the agent was working) is made on the draft as it now is
(`agent.rebase`). Without a model agent the phone offers the same change in those parts, one tap each
(TRUST.md #34).

**What a new draft keeps:** an agent's save replaces the draft, and the built-ins it leaves out are kept from
before with their shown or hidden (`agent.carry_over`). A built-in it lists with no value is removed on purpose and
never filled back in (`agent.CLEARED`), its shown or hidden staying the person's choice. A built-in that only makes sense
within another (`schema.WITHIN`: a neighborhood within its city, a city within its country) is never kept once the new
draft changes the one it sits within, and a country is never kept with a new city the world city list places in
another country (`agent.outside_its_place`); where the list can't tell, it is kept (TRUST.md #34).

**Close matches and questions** are each listing's own choices (`notify_close`, `notify_questions`), both off
by default and enforced by the Warden, each on its own. The app couples them: one "Close matches" switch per
listing sets both, and the account setting "always include close matches" (off until turned on) starts new
listings with both on; on a listing made before it, it turns both on, through the usual Warden-checked update,
only where the Warden would let out "Want to include close matches?" (no match yet, once ever,
asked only after the run's introductions); the person is told in that listing's chat. Settings never change a
listing's choices once it has its own. A yes to that question turns on both (TRUST.md #24, #25). "No match yet" is
known, for every kind of listing, once enough of its candidates are judged with no full match among them: at least one
full request's worth (`MAX_PER_REQUEST`) of its pairs have the Matchmaker AI's verdicts (only pairs judged in its own requests count, so
these are its own likeliest: likeliest first, or in board order without vectors; a verdict from another listing's
request never counts toward it) and every pair of its still waiting waits only on the run's cap, none sent and unanswered
or failed (`LLMMatcher._likeliest_judged`); a listing with fewer candidates is asked once all are judged. A live
listing with no match reads "Still matching" on its own phone, in its main agent's answer, on the match card and the
connector page, in fixed words read only from its own state and its own matches, whatever the board holds or the
Matchmaker AI is doing (a paused listing and a draft keep their own words; TRUST.md #173). Each listing's question alone,
and the pair requests holding a listing whose current version has had none sent before (new or changed), are asked
before older ones by the demo's line to the Matchmaker AI (`_judged`'s `is_new`, `_OffLock`'s front line). The rest are
judged on later runs through the same cap, so a full match found later still reaches it (and takes the question
away), and after a yes its close matches come from the same verdicts, one per run, through the same Warden checks
(TRUST.md #167). The one exception is the clearly marked simulated test people of a session of real accounts
(pre-alpha testing, `DemoSession.add_test_people`, ids `test<n>`, no account): their listings have close matches on, a
close match sent to one is answered by that simulated person (`_deliver`, through `_record` and the Warden's check like
any recipient's yes), and only that yes passes it on to the real person. Real accounts' listings are unchanged: off
until their person turns them on (TRUST.md #24).

**Verified people only** (`verified_only`) is a listing's own choice too, off until the person turns it on (never on
by default, dating included); the account setting "always verified people only", off until they turn it on, is where
a new listing's choice starts. A listing with it on is matched only with people whose account passed the ID check
(§5), and it is private like the notification choices: never shown, never in a view or a request to the Matchmaker AI.
Every view of a match carries the Warden's badge, "Verified" or "Not verified" (TRUST.md #71, #72).

**Holders only** (`holders_only`) is a listing's own choice too: "" (anyone) or one of its person's own private badges
(§2, "Badges"), as that badge's opaque board token. It is private in the same way, and asking for a badge needs holding
it (TRUST.md #89 to #92). A match through it tells both people they both hold the badge, and nobody else (#97).

## 4. Data model (v0.1)

```text
Person
  id, verified: bool, age_band, created_at, gender   # gender: one of GENDERS; age band and gender stated at
                                                     #   sign-up, or the ID check's once verified
  door                       # one of DOORS ("sms"; "known_client", "proof_of_work" for accounts opened before) or ID_CHECK; read only by
                             #   the Warden's entry check, never shown. One record per owner, every version kept
                             #   (Marketboard.person_as_of), so audits read the person as they were

Account (on the account only: never on the board, never sent to anyone else)
  plan: "free" | "monthly"; today's token count and which notices went out; settings ("always ..." switches, and the
  profile icon's style, one of AVATAR_STYLES, shown only to the person)

Listing                      # several per person (at most 5 live), versioned
  person_id, owner_id
  intent_text: str           # "Looking for a second violinist for a string quartet…"
  exactness: float 0..1      # 1 = exact, 0 = wide net
  fields: [Field]            # built-in fields and open details
  confirmed_shown: [key]     # sensitive built-ins the person chose to show
  notify_close, notify_questions: bool   # close matches, questions: off by default (§3)
  verified_only: bool        # matched only with verified people: off by default, private (§3, §5)
  holders_only: str          # "" or one private badge's opaque token: matched only with its holders (§5)
  updated_at

Field
  key: str                   # a built-in key ("first_name", "religion", …) or an open
                             #   detail's "about:name" ("me:instrument", "them:skill")
  value: str | [str]         # an open detail's value is always a list (one or more, no limit)
  visibility: "shown" | "hidden"
  sensitive: bool            # sensitive built-ins start hidden + off; open details never
  compare: "same" | "steps"  # open details only
  steps: [str]               # open details compared on a scale: 2-7 ordered steps
  required: bool             # wishes only: false = "ideally"; true only from the person's own words (§5)

Proposal  (internal to the room, never leaves as-is)
  person_a, person_b
  a_intent_met: bool, b_intent_met: bool
  score: float
  reason_fields: [key]       # built-in keys shown by BOTH people, plus exactly the
                             #   open-detail refs ("agree:{name}", "wants:{name}") both
                             #   people's shown details give (schema.detail_reasons)
  used_hidden_fields: [key]

Introduction  (the only thing about a match that leaves, via Warden exit)
  person_a_view: { shown fields of B, reason text from shown fields only }
  person_b_view: { shown fields of A, reason text from shown fields only }
                             # an open detail travels as {values, compare, steps, required}

DetailsInUse  (the shared list every personal agent sees, built by the Warden; §6)
  details, scales, values, phrases, places   # no counts, alphabetical
```

**Built-in fields** (`schema.FIELD_REGISTRY`, a fixed set):

- account facts (stated at sign-up, or the ID check's once verified): `first_name`, `age_band`, and on a dating
  listing `gender` (filled in from the account; the person chooses only shown or hidden);
- where and how to meet: `city`, `country` (free text), `format` (in person, online, or either;
  never on a dating listing, which is always in person; a hard bound on who can be found, so a model agent saves it
  only from what the person said about how they'd meet or what the request plainly needs, and otherwise asks; each
  save's summary says what the chosen format shuts out, `agent_llm._format_line`, and one that can meet in person with
  no place at all is told that only people online can be found until they say where; notes only, what a listing
  needs to go live is unchanged), `travel` (same city, up to 30 km, up to 100 km). Where a city is comes from the world city list
  (`places.py`, reading `places.tsv`: every city of 15,000 people or more, from GeoNames, CC BY 4.0), a city
  read only in the country shown with it; a model agent's save takes the list's names for both ("lisboa",
  Portugal -> Lisbon, Portugal), and a place the list doesn't know is kept as written and has no distance, never a
  guess. A city without a country is read only by its own name and only if it can be one city (all of that name in
  one country, or the biggest ten times any elsewhere; a country's name is never another country's city): otherwise
  no country is filled in and the agent is told to ask. A model agent's save also fills in the country of a name that
  stands for one city only (by its own name or another the list carries), and the city then takes its own name
  (`places.sole_country`); for another name it says which city it read it as (`places.other_name_of`), and another
  name several cities carry fills in nothing. A country filled in from the city is said to the agent and follows the city's shown
  or hidden until the person chooses its own. `city` holds a city or town: a smaller place written before a city of the
  country the save gives ("smaller place, city") leaves the city as the city (without a country the agent is told
  the list knows a city of that name and decides, since it may be a region), a city the list can't place is said to the agent
  so it asks which city or town it is (the smaller place goes in the hidden `neighborhood`), and for a listing that
  meets in person the save's summary says no distance can be worked out (in person only the very same
  city can be found) until it is placed (what the listing needs
  to go live is unchanged).
  The app's own agent never picks a country for such a city itself (`agent_llm.own_country`): for a city name the
  list has in more than one country, a country it saves is kept only if the person gave it (their own words for the
  listing name it by a name or code the list knows, not as part of a longer name, and the list has the city there;
  they set it on their profile, theirs whatever the city, `COUNTRY_THEIRS`; or they replied after their agent asked
  which country, `COUNTRY_ASKED`, with no other country the list has the city in, theirs for that city only,
  `COUNTRY_ANSWERED`), it is the one city the list reads the name as, or it is unchanged with the same city;
  otherwise the country they gave before stays if there is one, else it is left out and the agent asks. A region or
  country written into the city itself is read the same way. The Belong standard checks the data it receives, so a
  country another front end sends is that person's claim; confirming it with them is the front end's job;
  The Warden puts the shown city's center on every listing it admits (`Listing.center`, `places.placed`), the
  plain data matching reads, so nothing in matching opens a file;
- what the listing is for: `seeking` / `offering` ("looking for" / "you are" phrases: `offering` is the person
  themselves, the role they will be to whoever they meet), `headline`, `topics`, `pay`. The two phrases are the same
  only between equals, which a model agent states on its save (`same_role`); a save with the same phrase on both
  sides and no such statement tells the agent so every time (`agent_llm.ROLES_SAME`, a note, never a refusal), and
  every save's summary starts with the two roles beside the headline (`agent_llm._roles_line`);
- what the agent understood: `kind` (`dating` or `other`), and for dating who they'd like to meet
  (`wants_gender`) and those people's ages (`wants_age`); a dating listing also carries the person's own `gender`,
  from the account;
- hidden by default, values in the person's own words (short plain text, no list of choices):
  `children`, `neighborhood`, `employer`, and the sensitive categories `religion`, `politics`,
  `health`, `income_band` and `kinks` (intimacy, on dating listings only). A sensitive one is shown
  only if the person confirms it.

**Open details** are everything else a listing says, written by the person's agent on the spot:
nothing in the product lists their names or values. Each has a name ("instrument", "skill",
"noise tolerance"), says whom it is about (`me`: the person; `them`: what they'd like the other
person's own value to be; `both`: something about the request itself that both must share), and
how two values compare (`same`: they share a value; `steps`: places on an ordered scale the agent
writes out). The value "any" means open to any value of that name; on a scale it goes only in a wish
about the other person (their own value, or the request's, is one step). It says nothing two people
have in common, so it is never a reason. One entry rule (`schema.detail_problems`) holds for every
detail, checked by the Warden at entry and by the agents before saving: a name of 1 to 3 plain words
in any script (letters, the marks on them, digits) that isn't a built-in's name or a word the ID check or Belong
vouches for; short plain values and steps with no contact details and no "verified", "KYC" or "ID checked" (nor
in the shown headline, phrases, topics, pay or format, nor the first name, `schema.shown_claim_problems`), so only
the Warden's badge ever says whether someone is verified (§7); at most 12
details; a wish (`them`) and what the request needs both to share (`both`) are always shown. Open
details are never sensitive: a name, value or step with a sensitive word is refused and sent to the
hidden built-in category it belongs in, and intimacy is refused outright on a listing that isn't for
dating. Nor may they single out one person: the description's specific-person rules (an ex, "named"
+ a name, "works at" + a name) are read over each open detail too, written as "name: values" and as
its name before each value (so "named": a name counts), every text with its words one space apart,
and the identifiers rule (§5: a place to find them with how they look, three or more details of
looks, a distinctive mark) over the description, the listing's other free text about the person
sought and every shown wish together, with what the poster says about themselves (their "you are"
phrase and every open detail about them) read as theirs (`warden.detail_person_problems`; at entry the Warden names the
detail a problem is in, `warden.detail_person_findings`). Every save of open details (the model agent's,
the rule-based agent's, and the phone's Save draft) runs these rules first through one check
(`agent_llm.detail_save_problems`), so none can drift from the Warden's; the rule-based agent takes
off a detail it kept from before that the check refuses under the new description, and says so. The
model agent's save and the phone's Save draft also run the description's own rules, the full-name floor
included, with the same fields the Warden reads (`agent_llm.description_save_problems`, §5). A smaller place
the person names goes only in the hidden `neighborhood`, which never unlocks a pair; a pair found in it is told to
the model agent as that hidden detail, to leave out of the text, and a turn whose every save the floor refused tells the
person which words stopped it, keeping what they wrote (`agent_llm.quiet_reply`).

**One normalizer** (`schema.canonical`): every comparison, count, crowd and the shared list
compare text ignoring case, width, accents on Latin letters, spacing and "-", "_" or "/" between
words. Phrase matching and text ranking read words the same way, in any script (`text.letter_words`),
and places also drop every accent (`schema.plain_place`). Values are stored as written.

## 5. Matching rules

- **One kind of match.** The person's intent text + exactness define it. By default everyone matches everyone,
  verified or not.
- **Verified people only.** A fixed hard rule, both ways: a listing with `verified_only` is paired only with a
  listing whose person is verified (`Person.verified`, read from the board), for introductions, close matches,
  "also offer" questions and opportunities alike. Matching never decides, judges, asks about or proposes a pair it
  rules out (`matcher.verified_ok`), and the Warden checks it again at every exit (§7).
- **Holders only.** The same kind of hard rule, both ways: a listing with `holders_only` is paired only while its own
  person holds that badge and with someone who holds it too (`Person.held`, read from the board; `matcher.held_ok`).
  At an exit that pairs two people for the first time the Warden also needs a crowd: at least *k* = 20 other people,
  besides the two, who have held the badge for a week and have an active listing matching could pair with it on every
  fixed rule, both ways (`held_crowd`, `could_pair`: place, verified people only, shown wishes, dating's who and ages). An introduction is judged by the requirement it was first issued under (`Introduction.held_pair`):
  reissues ignore badges, and a yes counts (a close match is passed on) only while both still hold every badge in it;
  one that doesn't count reads on both phones as a yes still waiting (`demo.match_status`).
  Holders-only listings feed neither the shared list nor the Demand.
- **Where.** In person, two cities are in reach when the distance between their centers (`Listing.center`,
  from the world city list, each read in the country its listing shows) is within both people's `travel`;
  a distance needs both to show the same country, and a city with no center only meets a city of the same
  name. The Warden's "near one another" reason and an opportunity's "near *city*" use the same list and the
  same rule (`places.km_between`, within the longest travel distance).
- **Dating, or anything else.** Dating has fixed rules of its own (the gender each wants to meet, an age in the
  other's range, read from the shown `wants_gender` and `wants_age`; with no range shown, one age band either side of
  their own, asked about). A stated range is met only by someone whose every age this calendar year lies in it: "lo-hi"
  meets people turning lo + 1 to hi this year (one starting at 18 also meets people turning 18; a one-year range meets
  nobody else), checked both ways against the age each person turns this year (`schema.ages_meet`, `Person.age_years`,
  hidden), only after the Matchmaker AI's verdict (`matcher.ages_ok`), and at every Warden exit that pairs two people
  (`Warden.dating_ages_met`); before the verdict only the shown band is read (could anyone in it meet the range:
  `schema.band_could_meet`), so the judge never gets the age and which pairs it is asked about never depends on it. A
  hidden or missing band never meets a stated range; someone with no birthday must fit it with their whole band. Neither
  a wide net nor a close match widens a stated range, and "also offer" is never asked between dating listings
  (TRUST.md #172). Everything else is "other". **Whether what one looks for is what the other offers is the
  Matchmaker AI's verdict** (§8.3), read from what both show (their "looking for" / "you are" phrases, topics, open
  details, same-named ones whose values are words included) and their descriptions: code holds no rule about words,
  no list of activities, roles, synonyms or social words, and no word decides, proposes or refuses a pair. Every
  listing passing the structured bounds (kind of match, where and how they can meet, dating's genders and ages,
  verified and holders only, never one person's two listings) is a candidate; the order the AI reads them in comes from
  embeddings of the same entries it is sent, by how well each side's wants meet the other's offer. Without the Matchmaker AI nothing is matched: the pairs wait, and nobody
  is asked "include close matches?" meanwhile (with it, a listing is asked once its likeliest are judged, §3). What a listing is for, as matching reads it, is its shown structured
  fields alone (its kind; a listing showing both phrases and no kind is "other"; one showing neither isn't matched
  until its agent records what it is for): matching never reads the description, which is never shown and never in
  a reason. For a pair the AI read, an "also offer" question follows its verdict (only a listing whose wants it says
  the other nearly gives is asked), through every gate (the opt-ins, a way to meet, the bounds holding both ways after
  a yes).
- **Wishes.** A wish a listing shows (its `them` and `both` details) is read by the Matchmaker AI, with one structured
  exception code keeps: a wish on a step scale that the person marked required, or that a strict listing (exactness
  0.8 or more) holds, where the other listing shows its own detail of that name on the identical declared scale, must
  be met by `schema.satisfies` (one of the wished steps; a wide net, exactness under 0.5, also accepts the step next to
  one). A wish that says nothing ("any", or every step of its scale, `schema.says_nothing`) is always met, and so is a
  wish about the request itself (`both`) that the other listing is open on (`schema.open_on`). Every other wish (one on
  values, one only "ideally" wished, one the other side has no detail on that scale for) is the AI's to read. Hidden
  details are never read. The shared list (§6) keeps agents' names the same. Matching and the Warden share these
  comparisons, so they can't disagree.
- **A wish is required only from the person's own words.** A required wish shuts out every listing
  that doesn't show something to meet it, so an agent's guess must never do that. Whatever agent
  drafts a listing, a wish it saves as required stays required only by one of three fixed rules
  (`agent.ground_wishes`):
  1. What the person typed themselves for that listing says one of its values in full
     (`agent.wish_said`). Each word that says something counts in some form by the length rule
     `agent.same_word`, a number only as the same number (thousands separators don't matter; a decimal
     or a time, "2.5" or "9:15", is one number, never its parts) and with the word written right after it
     as one word, with or without a space ("5 km" is "5km", never said by 5 alone; 5 is said by "5km"),
     that word compared by its own letters, never the number's digits ("12 cups" never says "12 cm"),
     except a one- or two-letter word between two numbers ("7 to 9"), which joins neither, a word with
     the marks of its letters, in Hangul also with its particles after it (a syllable standing alone is
     a word), and anywhere inside a run in a script written without spaces (never inside a longer
     number, in digits or numeral characters); a run that mixes scripts is also read as its pieces, so
     a Latin word or a number written inside a Japanese or Chinese run counts; a value of only one- or two-letter words
     counts only with a word of the detail's name; the name alone never counts; a wish that says nothing
     always counts. Any one value said is enough: more values widen who meets a wish, never whom it
     shuts out for not showing the detail, so a value said about anything (one an agent adds next to a
     made-up one too) keeps it (TRUST.md limit 28).
  2. A save kept it as "ideally" earlier, so the agent was told to ask whether it must be met, and the
     few words the agent quotes as theirs for it (its `their_words`, at most `agent.THEIR_WORDS_MAX`)
     are all in the message they typed next, after the latest such save that told the agent to ask: their answer
     (`agent.answered`). A quote of anything typed before that save, or of a later message, never
     counts; the answer counts whatever it says (a word rule can't tell a yes from a no). The demo
     remembers on the person's own listing which wishes were kept as ideally and when, as of the latest
     save that told the agent to ask about each (`_Listing.ideally_since`, `DemoSession._note_ideally`;
     the draft carries that list only from the agent to the demo, `agent_llm.KEPT_IDEALLY`, while the
     notes that told the agent, naming those wishes, stay on the person's own draft like its other notes
     until the next save, so their own phone is sent them, unshown, and nobody else), and passes the
     messages typed since (`DemoSession._answers`); it forgets one when an agent's save no longer has
     the wish as ideally (a must now, or gone). A wish the person was already asked about (the same
     wish, kept as ideally, with a message typed since: `agent.asked_about`) is never asked about again:
     the agent is told so, and what to do on a no (keep it as ideally, and the exactness under 0.8),
     and when it was asked stays, so their answer stays the message after that question
     (`agent_llm.WISH_ASKED`, `EXACTNESS_ASKED`). The profile the agent builds on says the saved
     exactness (`agent_llm.profile_so_far`).
  3. The draft its agent's turn began from already had it as a must, and it is saved as it was or
     wider: it passed these rules when it was saved, or came from what went live. A turn's earlier save
     never stands in for that draft (`agent_llm.turn_start`), so a must put back as it was after a save
     that left it out stays.

  A wish about them whose every value is already among the person's own detail of that name only repeats
  who they are: what two people share already shows from both their own details, and an unmet wish makes a
  pair close at most. Code never takes one off; each save with one tells the agent to keep it only if the
  person said the other should have it too (`agent_llm.mirror_wishes`, `WISH_MIRRORS`), and before asking a
  question the agent checks the profile doesn't already answer it.

  Otherwise it is kept as "ideally": only made not required, never taken off, reworded, or made shown
  or hidden. At exactness 0.8 or more (`schema.STRICT_EXACTNESS`) every wish shuts out who doesn't show
  it, "ideally" ones too, so there every wish is held to the same three rules (a draft as exact counts
  its wishes as musts for rule 3), and a save with one that passes none is made less exact
  (`agent.ground_exactness`: `agent.UNSTRICT`, 0.7), never raised, nothing else changed; a model agent
  is told, and the wish is remembered as one waiting for an answer. What counts is the person's own
  messages in the chat of the listing a save lands on (a new separate listing: their messages from the
  one that led to the other listing's last save, `DemoSession._said_since`; a synthetic person taken
  over: also their description and messages, as the simulation counts them), never a turn the app writes
  for their agent (a change they made on their profile, the check when the agent replied without saving,
  a yes to a question); values typed on the profile don't count yet. A model agent's every save is checked
  against those words, for where it lands (they go to the check, not into the model's prompt: it has the person's messages
  only as its own conversation), and the agent is told
  which wish was kept as ideally, so it can ask, and its instructions ask it to keep at least one value of
  a must as the person wrote it for what must be met, next to any common form (`agent_llm.build_draft`,
  `typed_for`, `SYSTEM_PROMPT`); the draft of an agent that doesn't take them is held to rules 1 and 3,
  and on exactness by them, without being told (it gets no note), before it is kept (`demo.DemoSession.agent_message`), its exactness read as a model
  agent's is (`demo.DemoSession._grounded`, `agent_llm.read_exactness`). An exactness the person left as
  an older copy of their draft had it is the draft's as it now is (`demo.DemoSession._rebased`), so a
  change kept from that copy never undoes one made less exact meanwhile (when the phone sends that copy; one that sends none can: TRUST.md limit 28). In a turn after a change the person made themselves,
  `agent.keep_edit` already keeps every wish as they kept it. It is a rule of the person's own agent and
  session, not a Warden check: the Warden never decides who matches and never sees anyone's chat. It
  reads whether words are theirs and when they were typed, not what they mean (TRUST.md #45, limit 28).
  The Matchmaker AI is told that a wish that isn't required, and that the other listing says nothing
  about, never makes its answer "no" or "close" on its own.
- **A built-in wish only when said.** Who a dating listing would like to meet (`wants_gender`) and those people's ages
  (`wants_age`) decide whom it can match and whether it can start, so an agent's guess (all three genders while it is
  still asking) must never set them. With the person's typed words given (as for open wishes above, never in a turn
  after a change they made themselves), a save keeps one only by one of three fixed rules, else its value is taken off
  and the agent is told (`agent.ground_built_in_wishes`, `agent_llm.BUILT_IN_UNSAID`): the draft the turn began from
  already had that same value (the person set it on their profile, or said it earlier); the few words the agent quotes
  as theirs for it (`wish_words`, at most `agent.THEIR_WORDS_MAX`) are all in what they typed (`agent.quoted`: a word
  rule checks only that they are theirs, in any language); or matching's own reading of their words says it
  (`agent.wishes_read`: "anyone", a gender, an age range, "around my age" from their age band).
- **Both must be looking.** A pair is proposed only if A's intent is met by B *and*
  B's intent is met by A. Nobody is approached who didn't ask.
- **Never a specific person.** The Warden agent rejects intents narrow enough to identify one
  individual (names, handles, clues that together narrow to one person…), in the description, the
  shown free text and the open details. **Clues** follow one fixed rule
  (`warden.identifier_problems`): one or two common details of how someone looks describe many
  people and identify nobody, so only clues about the person sought count (never the poster's own:
  "I'm a cashier at", "I'm quite tall", "my beard", a mark on their own body; but a workplace or home
  they share with the person sought, "we both work at", "the same ... as you", is where to find them),
  over the description, the other free text and the shown wishes together, with what the poster says
  about themselves (what they offer, their "you are" phrase, and their open details about themselves)
  read as theirs, as if it began "I'm" (so a clue about someone else written there still counts), and
  the Warden refuses a place or time where that person can be found (an anchor: where they work or
  live, someone the poster saw or met, with "I", "we", "you and I" or no subject at all, "the" + a
  clock time, "the man" or another word for one person at or from a place) with any detail of how
  they look; three or more distinct details of how they look; or a distinctive mark (a scar,
  birthmark, tattoo or piercing described with where it is on them, "on her ...", "on the back of his
  ...", or what it shows). A looks word counts only where it describes a person (next to a word for
  one or before the person an anchor finds, said of one, standing alone between commas, in a list of
  looks, or the value of a wish about them), never a thing ("short sailing trips", "tall hedges", "a
  hair salon", "glasses of cider"), and a looks noun followed by a word that says what it is like
  counts where it is someone's feature ("with hair tone ...", "...; beard trim ..."); a workplace or
  home counts only at a place ("at" + an article, a possessive, a number or a name), never "works at
  night". Every text is read as it looks: a character that shows nothing never hides a rule. It reads how the sentence
  is built, with the few looks and workplace words of the rule it replaced, the marks, a few words for
  where someone lives or was seen or met, and words for a person; English only (TRUST.md limit 26). The model agent's save and the phone's Save draft run
  it too, with the same fields (`agent_llm.description_save_problems`, `detail_save_problems`); the
  rule-based agent's save runs it over open details read with the description (`detail_save_problems`),
  and the description it writes is checked at entry (and by Save draft, when the person saves). Names are
  kept out in three layers, the AI only ever stricter:
  1. The Warden's fixed floor (`warden.full_name_pairs`): two capitalized words in a row in the
     middle of a sentence look like a full name, in the description and the shown free text, also
     with lower-case name particles between them ("van", "dos", "de la") or after an initial's full
     stop ("K. Mensah"). No typed list of places, languages or titles: a word is never part of a name
     only as the pronoun I or its contractions, a word written all in capitals, a month or a weekday
     (the standard library's calendar), or part of a place written out whole: the city or country the
     listing itself shows (built-ins only, shown only: never an open detail or a hidden value), or a
     place on the last shared list the Warden built (§6; `warden.never_names`, `Warden.listed_places`).
     One word of a place with more words unlocks nothing alone. A live listing keeps the listed places
     it was accepted with (`Warden.kept_places`), so a later list never refuses its next update. The
     model agent's save and the phone's Save draft run the same floor with the same fields
     (`agent_llm.description_save_problems`), so they agree with entry.
  2. The person's own model agent judges words and context (a name in lower case, a first name or
     nickname alone, clues that fit one person). Both providers share its instructions and its tool,
     where it sets `singles_out` when it judges a request singles someone out: `build_draft` then saves
     nothing and the person is told why (in fixed words, even if it saves something else or its provider
     refuses to go on), and the same request sent again in that turn is refused too. It can only refuse,
     never let through what the floor refuses;
     when the floor refuses two capitalized words that are really a place, a title or a thing, it is
     told which two, rewords them and tells the person, and the rules check the new text. The
     rule-based agent has no model: it relies on the floor.
  3. The Matchmaker AI (§3, §8.3) says per listing whether it seems to hunt one particular person, asked
     about that listing alone (so no other listing's text can get it flagged), and then drops all that
     listing's pairs until what it sees of the listing changes. It can only leave pairs
     out, never add one, and can't explain itself to the person (`hunts_one_person` in `LLMMatcher`;
     instructions to a model, tested with stand-in judges).
- **AI suggests, the person decides.** Defaults for exactness and hidden/shown come
  from the intent; the person can override everything.

## 6. Privacy rules for hidden fields (always on, not user-configurable)

- **Never the only reason.** A proposal must be justified by shown fields alone; a
  hidden field may only *raise* a score.
- **Only counts in a crowd.** A hidden field value is used only if at least *k*
  other people share it besides the two being matched (k = 20, `schema.K_CROWD`). The crowd is
  counted in people, not listings, on active listings, with values compared canonically. A wish
  about the other person (`them`) is never a hidden value: it is always shown.
- **Never in the reason.** Reason text is generated only from fields shown by both. For open
  details the Warden works out itself which ones the two have in common (`schema.detail_reasons`)
  and accepts a proposal only if it cites exactly those.
- **Never shown, at any stage.** Hidden details are never shown to anyone: not before a match, not
  after both say yes, not to the people you're connected with. They are used only for matching. There
  is no reveal or compare (an empty comparison would tell that the other person's hidden answer
  differs); the independent audit reads everything handed to each person for another's hidden value
  (leaks A26).
- **The shared list of details in use.** So that agents writing details on the spot name them the
  same way, every personal agent sees one list of the open details (name, whom it is about, how it
  compares), scales, values, phrases and places already in use. It is effectively public, so: the
  Warden alone builds it, from the Marketboard alone (no Matchmaker input), at most once a day; an
  item goes on it only when *k* = 20 different people show it, counted only from active listings
  unchanged for at least 7 days; never from anything hidden or sensitive, never a sensitive word,
  contact details or anything but short plain text shaped like what it stands for (a phrase at most
  6 words, anything else at most 5, no sentence punctuation; a word is a run of letters and digits
  whatever joins them, a capital after a lower-case letter starts one, in a script written without
  spaces every 3 letters count as a word, and in any other a run longer than 12 letters counts one
  word for every 5); no
  counts, alphabetical, capped (200 detail items, 300 phrases, 100 places). Agents get it as data
  after a fixed line, never as instructions, and check every entry against the same shape with
  their own code. The crowd, the shape and that line are what keep instructions off it; no fixed
  rule can tell every instruction from a phrase. The independent audit rebuilds it from the same
  board and requires the same list.

### 6.1 Your info, suggestions and opportunities (below your listings)

- **Your info** is the person's main profile: what they set on it themselves or tell their agents about
  themselves (never written back from a listing: editing a listing changes only that listing; a new
  listing's profile is filled from it, a model agent putting on, with its shown or hidden choice, only
  what bears on what that listing is for, saying so when it does and never mentioning an unrelated item, the
  rules agent taking where they are): the built-ins that
  say something about them (`schema.INFO_BUILT_INS`) and their open details about themselves (`me`)
  (their age band and gender are account facts, stated at sign-up or the ID check's, shown beside it, never items),
  each value once, several values kept, each value keeping its own shown or hidden
  (hidden wins for that value; a sensitive one always hidden; the phone shows an item's shown and hidden
  values as separate rows), plus what they tell their agent about themselves in its own chat (a
  model agent saves through a `save_info` tool, each item held to the rules a listing is; the rule-based
  agent reads it as it reads a request). Never a wish. They can switch items shown or hidden and remove
  them. It goes only to their own phone: never on the Marketboard, never to the Matchmaker or the
  Matchmaker AI.
- **Suggested for Your info** (the owner's decision, 2026-12-05): what the person tells one listing's agent about
  themselves (its `about_me`, and `about_me_hidden` for what they asked to keep hidden) is never added to Your info by
  itself. It stays with that listing and shows on their own profile (the web app's and the phone's Your info) as a
  suggestion, one per value, shown or hidden as the agent saved it (a hidden one in the hidden band's look, its note
  "Not used until you add it, never shown", since a pending suggestion feeds nothing), with "Add" (secondary) and
  "Dismiss" (ghost), each button carrying its suggestion's key and value, never coral (`your_info.pending`, `DemoSession._info_pending`, the phone's
  `info_suggested`). Add puts it in Your info as their own, through the same path as Your info's chat
  (`accept_info_suggestion`, `info_accept`); Dismiss means that value isn't suggested again from any listing, nor is
  one they removed from Your info (`dismiss_info_suggestion`, `info_dismiss`). A deleted listing's suggestions go with
  it. A listing's agent, and a connected AI's save in the listing's chat, says "I've suggested adding ... to Your info"
  in fixed words only when its save suggested something new (never "your profile", which in a listing's chat is that
  listing's own); the main agent is told the suggestions (its own view only) and adds or dismisses one only when asked.
  No reply says a suggested value was added or is on the listing: each save's result tells the model in fixed words
  built from the draft what is only suggested and not on that listing (`agent_llm.about_me_line`, in `_summary` and
  the main agent's `_main_for_model`), and any sentence of a reply, the listing agent's or the main agent's relay of it,
  that names such a value (not on that listing's profile, shown or hidden) and isn't a question or the app's own fixed
  words is taken out (cut only at real sentence ends), with fixed words saying it isn't on this listing's profile and
  what is suggested for Your info; a value newly suggested that turn is said to be off the profile even when the reply
  names nothing, and a value counts as on the profile only when a field that can describe the person holds all of it
  (`agent.without_claims`, `DemoSession._held_to_save`, `_main_held`). On the listing itself (the owner's decision, 2026-12-06), a model
  agent is told (an instruction, `agent_llm.SYSTEM_PROMPT` and `about_me`'s description, shared by the OpenAI agent)
  that what the person says about themselves goes on that listing, on every kind including dating, as an open detail
  about them it names itself (`schema.detail_problems`), shown unless they asked to keep it private, in the same words
  as its about_me value, so a match sees it and the off-profile words above fire only for a value truly off it; only
  what they said for that listing (after a separate listing starts, what they said for the other one only when it
  bears on this one or they ask). It is told never to put a sensitive one there, only in its hidden built-in detail,
  shown only on the person's own confirm; the fixed rule (`schema.detail_problems`) backs that only for words on the
  published sensitive list, and the person sees and can hide every detail before matching starts. The rules
  agent reads self-facts only in the shared list's words (`agent.listed_details`) and already puts them on the listing
  as shown details about them on every kind; it suggests nothing for Your info. Carry-over to a new listing, suggestions and opportunities read only Your info, never a pending suggestion; nothing
  of one reaches anyone else, the presenter's log or the Matchmaker AI. On the server of real accounts Your info is kept
  with the account's listings across a restart (TRUST.md #75); the demo keeps it in memory.
- **What a person could offer** is read from their info by one fixed rule (`your_info.fit`): a word
  of what someone looks for, in some form (`agent.same_word`), grammar aside, in a value of an item
  they show that isn't sensitive and isn't where or who they are. No word list.
- **Suggestions** (on by default; Settings turns them off): one line under the listings, "*what* is
  wanted in *city*. Start a listing". What is wanted comes from the Warden's Demand, built like the
  shared list: from the board alone, at most once a day, the shown "looking for" of active listings that
  aren't dating in a shown city and country, once *k* = 20 different people show it on listings
  unchanged for 7 days; nothing hidden or sensitive, short plain text, no counts. It is suggested only
  when it fits the person's info and none of their listings offers it, one at a time, dismissable; the
  Warden checks each is exactly an entry of the day's Demand in one of the person's places
  (`Warden.exit_suggestion`). Starting a listing from it opens the usual agent chat with what they'd
  offer filled in; nothing goes live until they start matching. Audit A9 recounts each one.
- **Opportunities** (off until the person turns them on): a grey section, up to 3 cards, each a real,
  active listing by someone else (never dating, never their own) looking for what their info says they
  could offer. The listing they'd make from their info is built for it (offering what it looks for,
  looking for what it offers, their place (the one of theirs it is near, each city with its own country) and the
  details it wishes for, what its request shares in only the values their info shows, with their own shown or hidden),
  the pair is decided by the Matchmaker's own rules, and the card is let out only through the checks an
  introduction passes (`Warden.exit_opportunity`): only what that listing shows to anyone it is matched
  with, a reason from fields both show, no hidden value used. A card is a look at someone's profile, so
  the Warden caps it like an introduction: only for a person with a live, active listing of their own;
  at most `OPPORTUNITIES_PER_DAY` (6) different listings shown to one person in 24 hours, dismissed ones
  included; each listing shown counts once per person a day against that listing's daily introduction
  limit. "Interested" is a direct match: that listing becomes theirs, goes live through the entry check,
  and is proposed to that one listing through the Warden's introduction check (`DemoSession._deliver`, the
  same path as every match), their tap counting as their yes; they are connected only once the other person
  says yes too. A wish their info lacks is asked by their agent first, and nothing goes out until then. Dismissed
  cards stay dismissed. Audit A10 checks each card, and the would-be listing against the person's info
  as they set it. `belong run` includes a pass big enough for a crowd (`sim.belong_tab`), so A9 and A10
  always audit real outputs.

**Public badges** (`badges.py` public_*, `badge_review.py`, `proof_check.py`; the product: site content, BADGES.md,
"Public badges"): owned by no one, checked by Belong, applied for through the chat. The person tells their main agent what they want a badge for, in
their own words; the agent (a model) chooses the badge's name (a short neutral name for the role or status, reusing a
made badge's name that fits: it is given the made badges' names, public, after `main_agent.MADE_BADGES_PREFIX`, through
`Warden.exit_public_badge_names`; never a name still waiting) and the proof it proposes (`PROOF_KINDS`: identity
document, email code, public register, the issuer confirms; an identity document only while the ID check is on) and
whether it lapses, and calls `apply_for_badge` (`DemoSession._main_apply_for_badge`; exactly those three fields:
`main_agent.badge_args_ok`). Every ask meets fixed rules first
(`public_name_problem`: Belong's trust words, official wording, contact details, a slur, 1 to 5 plain words, no word
passing digits, another script's letters or compatibility forms for its letters (codes such as a level, size, class or ordinal beside a number, numbers inside scripts written without spaces, and the scripts Unicode's highly restrictive profile writes together, where Latin meets the others only beside a short initialism, pass); `public_proof_problem`). Something sensitive about the person is never a reason to refuse a name, neither in the fixed rules nor in the review: applying is their own choice to share it, and a public badge they hold shows only where they choose (today only on their own profile while turned on, and on their own application card). A person has at most `PUBLIC_BADGES_MAX` (3) public badges at once, counting every one of theirs not over (waiting to open, waiting for proof, being checked, held and turned on; closed and refused ones, and held ones turned off, don't count); at the most a new ask or application isn't made (`public_ask` outcome "full"; then `Warden.check_public_badge_count` on their own applications takes back any that got through), the reply says so in fixed words (`main_agent.BADGE_FULL`) with the card of each one that counts under it (never one that is over), and they withdraw one, or turn off or leave a badge, on its card themselves before asking again; never one removed for them, and no daily cap on asking (interest counts different people, so asking again never inflates it). Asks with one key
(`public_key`: case, widths, accents, look-alike letters and a plural last word read as one) are one proposal; a name someone else asked for and Belong refused starts a new proposal (the refused one keeps its answer for its own askers), so asking never tells that someone asked; an account's deletion takes its asks and any proposal left with none, and sends one in review below the number back to waiting. Tables
`public_badges` (ref, name, key, state waiting / reviewing / made / refused / removed, days, who reviewed, a refusal's
code, the proof proposed and the proof made, its severity and review rules' version, why it waits to go back to review,
its number) and `public_badge_asks` (only a keyed hash of the ref and the account, the name and proof that person's agent
asked with). No count of anyone's asks or proofs is kept (the old daily proof count's table is dropped when the store
opens: `accounts.RETIRED_TABLES`); every change to a table's columns takes a new schema version (now 15), so an older
server refuses the database rather than opening one with columns its audit doesn't know. A refusal stored for a reason no longer one is dropped with its asks when the store
opens (`BadgeBook._refusals_retired`). Once different people's asks reach the admin number `public_badge_interest` (1 for now), the
proposal goes to Belong's review: its review agent (`badge_review.AgentReviewer` on the session's model agent's strict
JSON call; `DemoSession(badge_reviewer=...)`, "auto" on the server, `BELONG_BADGE_REVIEW=ai|rules`), sent only
`badge_review.request` (name, similar names, allowed kinds, proposed proof, and for a made badge back for review how
it is proven now and why: `severity`, `recheck`), answer read strictly (`read_review`, with one severity),
anything else left in review and tried again after 30 minutes (no Belong-wide daily cap on reviews); or, without one, Belong staff in
the admin panel's Public badges card (approve with proof kinds, lapses and severity, refuse with a reason, remove, clear; each an
`admin_public_badge` receipt; interest floored). An approval meets the fixed rules again (`public_decide`) and the badge
is made with its proof written down as fixed kinds. Every public badge is verified (the owner's choice): answers to a few
questions are no proof kind (`badges.RETIRED_KINDS`, never in `PROOF_KINDS`), not alone and not as one of "any one of
these", so a name only answers could show (an interest, a pastime, a taste, a fandom) is refused in fixed words, "Belong
only offers badges it can verify" (`unverifiable`): by the fixed rule when its agent proposes answers or no proof at all
(`public_proof_problem`), by the review otherwise; never made with lighter proof. A badge made, applied for or held on
answers before is closed by code when a book opens on the store (`BadgeBook._unverified_removed`: the badge removed with
`why` `unverifiable`, its setup dropped, every application and holding closed and its person told once; a holding of
another badge granted on answers closes the same way), and `RULES_VERSION` 7 sends every made badge back to the review
once. Anything offered again for a light interest will be something other than a badge. "Too broad" is only for a name
that can't be given one sensible proof at all, never because narrower, professional or specialist kinds of it exist: those
are their own badges if anyone asks for them. Only a name that would mean a formally granted status whose kinds are proven by entirely different
documents, with no reading that has one lightest sensible proof, may be answered `narrow` with 2 to 5 narrower names (the
review's own judgment, no list in code, examples in the prompt unrelated to any report; TRUST.md #154): each through
`public_name_problem` and `Warden.exit_badge_choices`, never the broad name again; the proposal is refused (`too_broad`,
nothing made) and keeps those names (`narrower`) while its askers' asks last, offered as buttons on the refusal's own
reply (the chat entry's `choices`, through `exit_badge_choices` again when offered, `DemoSession._badge_choices`, each
offer audited by A29 against that very proposal) and in their agent's fixed line (`main_agent.badge_narrower`, "Pick one
below."); a tap sends "I'd like the ... badge." as their own message, asking as usual. Every refusal records the review
rules' version it was decided under (column `rules`); when the rules change (`badge_review.RULES_VERSION`), every refusal
the review agent judged by its own judgment (`badges.JUDGED`: never the fixed rule's codes, a proposal left waiting, or
Belong staff's) under an older version is retired with its asks (`BadgeBook.public_refusals_retired`, at the session's
start and where re-reviews run), so asking again reviews the name afresh, at most once per version.

**Shown or off** (`badges.BadgeBook.public_set_active`, `DemoSession.badge_public_active`; TRUST.md #161): every public badge a person holds has a switch on its card, "Shown on your profile". Turned off, it is still held, so they never apply again to bring it back, and it still lapses by its own rules, but it isn't on their profile, isn't shown to anyone and isn't used for anything; turned on, it is as before. At most `badges.ACTIVE_MAX` (3) are on at once: turning on one more is refused in fixed words ("You can show 3 badges at a time. Turn one off first."), by the badge store and again by the Warden's own count (`Warden.check_public_badge_active`), so a person may hold more than 3. A new holding starts on while fewer than 3 of theirs are, else off, and their agent's line and its card say so in fixed words; holdings from before the switch (accounts schema 18) are settled by code the same way, oldest grant first, on their holder's next read. The person's own agent can turn one on or off when asked (`set_badge_active`), through the same method as the tap, and remove one of theirs or withdraw an application when asked, after confirming which (`remove_badge`, the card's own Remove: only their own, in fixed words). Public badges never reach the board, a match, an introduction or the Matchmaker; holders-only listings take private badges alone, which have no switch.

*What a badge may stand for* (TRUST.md #147). General morals and common sense are always the baseline: Belong's review
(`badge_review.REVIEW_SYSTEM`) refuses a badge that stands for something against the law almost everywhere, doing it or
being someone who does it now, a status or condition that means doing it again and again included (`illegal`; something
over, or recovering from it, is not doing it now), or wrong by common sense: harming or endangering people or animals, hate, sexual content, demeaning or degrading people,
glorifying crime or violence, deceiving or defrauding people (`harmful`), each with fixed plain words in `badges.REFUSALS` ("Belong can't offer that
badge because it's about something illegal."). A card goes under the reply only when it shows more than the reply says or
offers something to do: one that is over has no card at all (the reply says why), and the web app gives a card no Open
control under a reply that already says all it shows. One card per reply about the same thing: apply_for_badge's reply is
the turn's whole answer about their badges, so a `show_cards` of their badges in the same turn adds nothing
(`main_agent.covered`, `SAID_BADGES`), and the very same card is never put twice.
The review is never given a country (the badge is public and owned by no one; `badge_review.REQUEST_KEYS`, audited by
A29), even when every asker has one, and nothing country-specific is written into a badge; something lawful and ordinary
in many countries though restricted in some is left to each applicant's own check. A country only informs, and only
toward refusing: when Belong's ID check (on: `switches.verify_on`) verified the applicant, the issuing country of their
document, kept as an ISO 3166-1 alpha-2 code alone (`payments.document_country`; `accounts.AccountStore.id_country`,
only while verified by the ID check; never in `get()`, never written from a phone's save), is read from the ID check at
the moment the check runs and never held with their proof (`DemoSession._applicant_country`; a kept country step of
theirs goes from memory once the ID check no longer gives that code: `_drop_country_requests`), and the proof check first
runs a country step (`DemoSession._country_step`;
`proof_check.country_request`: the badge's name, its kinds and the code, nothing else; let out only through
`Warden.exit_country_request`, which checks that shape and the very code; answer read strictly by
`proof_check.read_country`: allowed, not allowed, or no verdict). A strict not allowed closes that person's application
alone (`badges.COUNTRY_REFUSAL`, "it isn't allowed in your country") before their proof is sent anywhere; allowed
grants nothing; no verdict is tried again, then closes. The answer is kept in memory per badge and country. Without a
country (the ID check off, not done, or verified by hand) the baseline alone decides: no region field, no listing-place
fallback, never asked. Audited by A22 (the stored code) and A30 (each country request's code is its own applicant's,
read from the store with the audit's own SQL and from each seated person's slot by the audit's own rule, and no country
request at all while the ID check is off).

*Applying* (`badges.py` "Applying"; TRUST.md #141, #145, #146, #147). What the person asks for is a badge to hold, so the ask
is their application. A badge Belong has made: the application starts at once. One not made: it waits ("Your application
waits until the badge opens", the same words whatever the count), and when the badge is made every asker gets an
application started under the same keyed hash as their ask (`public_decide`; table `public_badge_apps`), waiting for its
own proof (`APP_START`), never held. Opening a badge writes two public receipts (reviewed, made) whatever how many asked,
never one per application. A badge still waiting after 180 days closes for its askers (`not_opened`, its asks deleted at
once) and is deleted 30 days later. The person can withdraw at any time (`badge_public_leave` -> `public_leave`): a waiting application is their
ask alone, so it stops counting as interest, a proposal with no ask left goes, and one in review below the threshold
waits again. The person sends proof on the application's card in the web app (`badgeAppCard`): a photo, shrunk and saved
again as a JPEG on their own device, and, for a badge a public register shows, a register or license number, through
POST /me/proof (`_proof_upload`, its own body cap; `badges.proof_problem`: JPEG, PNG or WebP of at most 4 MB, text of at
most 120 characters, never an email address; no count per account or day, only each application's own tries). Which
proof shows a badge is Belong's review's choice for that badge, case by case, from the kinds Belong can check now, and
whether all of them are needed together or any one is enough (`badge_review.read_review`'s `together`, kept on the badge;
never a rule keyed on severity, which still sets how strictly the AI judges; TRUST.md #157). Code holds only shapes
(`badges._approval`, `_covers`): with kinds needed together, `public_proof` takes an application only with every one of
them (each document photo in its own slot, "The document that grants it" and "Your ID" when both document kinds go
together: `two_slots`; a register number as text; a link for a code on a profile), the examination judges them as one
proof (with both photos it answers `names_match`, `proof_check.verdict_schema`, and only a strict approve with the names
matching grants: `read_verdict`; names that don't match send it back as `badges.NAMES_DIFFER`, never naming either), and
`public_check_decide` never holds one without every kind; a held one says its kinds joined by "and" (`proven_line`). An
ID photo as badge proof needs no ID check (`badge_review.allowed_kinds` ignores the switch; text codes and the sign-up ID
check stay off). A code on a public profile (`badges.PROFILE_CODE`; TRUST.md #158): the badge's setup names 1 to 5 sites
where such a profile shows it (`proof_check.read_setup`'s `sites`, bare public domain names by `badges.site_problem`,
the Warden's own copy `badge_site_ok`), the card shows the application's own one-time code (`badges.profile_code`, from a
keyed hash of a random salt on the application, never stored), the sites, a copy button and a field for the https link,
which must be on one of those sites (`link_problem`); Belong opens the page (`proof_fetch.Fetcher`: public addresses only,
at most 3 redirects each checked again, text or HTML of at most 1 MB, its visible text kept), code finds the code on it
(`code_on_page` in `BadgeBook.public_page_checked`; without it `CODE_MISSING`, an unopenable page `PAGE_UNREACHABLE`, and
nothing goes to the AI), and only then the link and the page's text go to the examination, which judges whether that
profile shows the badge. The proof is
held in memory only (`BadgeBook._proofs`) until the decision,
never 24 hours or more (`PROOF_HOLD_HOURS`, `public_expire_proofs`: then closed as unchecked), at most 200 at once
(`PROOFS_HELD_MAX`); a new book on a store sends applications left being checked back to waiting for proof
(`_proofs_lost`). A code sent to an email address isn't a proof kind yet (`badge_review.NOT_YET`). Belong's proof-check
AI alone decides (`DemoSession.proof_checks`, `proof_check.py`): with the applicant's ID check country, the country step
first (above); then a research request once per badge (name and proof kinds
only, with web search: the real documents and records that prove the status, who issues them and how they differ across
countries), then an examination (badge, proof kinds, research notes, the badge's checklist and where list, and the proof) with web search only by
`search_allowed` (a register badge and a number-shaped text), both on OpenAI's Responses API, store off; the answer read
strictly (`read_verdict`: approve with reason shown, refuse with a fixed reason, unsure sent back as not shown, with a
checklist which item numbers a proof that didn't show it missed, or no verdict; the card and the agent's line say those
items' own words, TRUST.md #153; and always which part of what was sent a refusal or unsure is about, one of the
parts that were sent (`verdict_parts`: the document's photo, the ID's photo, the number, the profile link) or all, none
with an approval: a sent-back proof keeps that part with its reason while it waits for proof again (`again_part`), and the
card and the agent's line say it in fixed words built from the reason and the part alone, `badges.AGAIN_PART`, TRUST.md
#149); no verdict (an error or an answer out of shape) is tried again after 1, 5 and 15 minutes
(`CHECK_BACKOFF_MINUTES`, `backoff_due`) while the card says checking is taking longer (`late`, `CHECK_LATE`), then
closes; only the error's type name goes to the server's error output (`DemoSession._said_error`); at most 100 checks a
day; a verdict counts only for the proof it was sent
(`check_open`). The checker is opt-in: only `BELONG_PROOF_CHECK=ai` with `OPENAI_API_KEY` (`checker_from_env`); turned
on, the proof (a photo of a real document included) goes to OpenAI. Approved: held, until a year at most or the proof's
own day when the badge lapses (`HELD_DAYS`); leaving or withdrawing deletes it (`badge_public_leave`), each asked first on
the card. Without a checker nothing is granted and the card and the agent's reply say checking needs Belong's AI. No
staff decide an application: the admin panel shows application counts by state, floored
(`Warden.exit_admin_applications`). The person's phone, web app and agent see only their own applications
(`badges.applications`, four states: waiting, proof, checking, held; `Warden.exit_badge_applications`), in the
web app's chat a `badge_application` card, or all of them through `show_cards` kind `badges` ("Here are your public badges
and applications.", or plainly "You have no public badges or applications right now."). An application that is over, for any reason
(Belong refused the badge, proof refused for good, tries run out, never checked, the badge removed, it ran out, its
country, too few asked in time), is deleted from their view at once: no closed card, row, count or chat card. Their agent
says why once in fixed words (`BadgeBook.public_closures_of`, a note in memory only; `main_agent.badge_closed`;
`public_outcome` for the reply to an ask), and the store keeps of it only what a fixed rule needs (`_app_closed`: a closure
in `APP_FINAL`, proofs sent back, a misfit mark; nothing else of it, never shown, deleted after `APP_KEPT_DAYS`); a new book
on a store trims what was kept before (`_closed_trimmed`). Audited by A29 (no closed row shown) and A30 (no closed row kept
past its rule's need); a held public badge shows
only there (not on the demo's phone or its Badges page). The agent's reply is fixed words (`main_agent.BADGE_*`,
`FIXED`; `BADGE_APPLIED_IN_APP` where the chat draws no cards, `BADGE_APPLIED_NO_CHECK` without a checker). Without a
model the rule-based agent says it needs Belong's AI agent (`BADGE_NO_AGENT`) and applies for nothing. Audited by A29
and A30 (A30 also: keyed digests tie each examination to its own application's proof and the badge's notes; no proof
held 24 hours; each decision's fixed receipt count). Public badges held don't yet count for holders-only listings.

*The ID check's name in place of the ID photo* (TRUST.md #160). For an applicant verified by Belong's ID check, the
name printed on their identity document as the check read it (`payments.document_name`, `accounts.id_name`, schema version
16; kept only while the account is verified by the ID check, never shown) stands in for a photo of that document: the card
asks no ID photo (`id_checked` on their own application row), `BadgeBook.public_proof` (`named`) takes none and counts
the identity document as sent, and where an identity document alone is enough nothing more need be sent. Their own
examine request carries `verified_name` (read from the ID check as the check runs, `DemoSession._applicant_name`, let out
only by `Warden.exit_verified_name`), compared with the credential document's name (`names_match` whenever a photo and the
name go); a proof whose name is gone by then goes back to waiting for proof (`public_proof_back`). Staff-verified accounts
and the trial (ID check off) still send the photo.

*Severity, and a badge's proof set right again* (TRUST.md #151). Belong's review gives each badge it makes one severity
(`badges.SEVERITIES`: light, standard, serious, critical; `read_review`, `public_decide`, column `severity`), from how
important it is and the harm a false holder could do. It is the one thing that sets how hard proving the badge is, through
Belong's AI and never a table in code: the review picks proof kinds fitting it, by common sense about proportion (the
lightest proof that genuinely shows the status; only a formally granted status takes a document or a register; an
interest, a pastime, a fandom or a self-described identity is no public badge at all); the setup step is told it; the
examination is told it and judges by it
(`proof_check.SEVERITY_TEXT`). It shows only as how a held badge was proven (`badges.proven_line`, a row's `proven`)
and on the admin panel. A made badge goes back to Belong's review (`DemoSession.public_rereviews`,
`public_rereviews_pending`, `public_redecide`) when it was decided under older review rules than
`badge_review.RULES_VERSION` (column `rules`), or with a `badges.RECHECKS` code at most once per version (`public_recheck`,
columns `recheck`, `rechecked`): the setup step's strict `fit` (`badges.SETUP_FITS`: fits, no_such_issuer, too_heavy,
too_light) other than fits, instead of publishing that setup; or `MISFIT_APPLICANTS` (5) different applicants with a proof
sent back as not fitting (`MISFIT`; column `misfit` on their applications, cleared at each re-review). A re-review is
read as strictly as a review, changes only the kinds, expiry and severity (the fixed rule on the name again), never
removes or grants; with a change or a newer version the badge is set up again, waiting applications see the new card, held
ones keep holding, and a checking one whose proof no longer fits goes back to waiting for proof (`again` =
`badges.BADGE_CHANGED`, not counted in `wrong`). A holding says how it was proven when granted (columns `proven_kinds`,
`proven_severity` on the application, written by `public_check_decide`, cleared when it closes; schema version 11), never
the badge's kinds now. A failed re-review, or one that would leave a badge from before severities with none, is tried at
most `REVIEW_TRIES` (3) times per rules version (column `review_tries`), then the badge is kept as it is with its setup.
One `public_badge_reviewed` receipt each ("reproven" or "kept").

*What to send, and sending again* (TRUST.md #148, #149, #150, #153). Each made badge is set up once by the proof-check AI,
and again once per setup rules version (`badges.SETUP_RULES`, column `setup_rules`, `BadgeBook._setups_renewed`)
(`DemoSession.badge_setups`, `proof_check.setup_request`: name, kinds, severity and that badge's research notes only, the
research step run first, with no tool of its own; `read_setup`: the line, no questions (always empty), one line saying
what the badge means, 2 to 5 checklist items of what its proof must show and a where list (0 to 8
entries, `WHERE_MAX`: for each of the main countries that formally grant the status, its ISO 3166-1 alpha-2 code and one
plain phrase, at most `WHERE_ITEM_MAX` characters, naming that country's proper document or register and who issues or
keeps it; empty when no one grants it or it is the same everywhere), and `fit`, any link, citation
or markdown refusing the whole answer), let through only by `Warden.exit_badge_setup` (`badge_setup_problems`: one plain line, no contact
details, trust wording, words to an AI or anything sensitive; no questions, and only for a badge whose kinds are the fixed
ones; the line never asks for an identifier, contact details, money or a hidden detail, and may name its document; the meaning, each checklist item and each where phrase by the same fixed text rules, each
where country a real code on the published world list, `setup_where_entry_ok`) and kept on the badge
(`public_setup_done`; columns `guide`, `questions`, `about`, `checklist`, `where_list`, `setup`). The where list is the
same for everyone: the card lists it under "Where it comes from" (the browser names each country) until the applicant
says where they hold the badge (below). It runs in the
proof check rather than the review so every made badge gets it, whoever reviewed it. Only failing parts are taken out (`badge_setup_reduced`): a failing line leaves fixed words from the
kinds (`proof_line`, in plain words), a checklist with fewer than 2 items left is dropped (the fixed words show), a
where entry that fails is dropped alone (none left: no list); too little left is a failed try, asked afresh
up to `SETUP_TRIES` on the same backoff, then none until `SETUP_RETRY_HOURS` have passed, when it is tried again
(`public_setups_pending`), so fixed words never stay on a card for long. Why a setup was unreadable is said on the
server's error output as one fixed code (`proof_check.setup_problem`: shape, fit, link, guide, about, where, parts), never
its words. The research step's notes come without the citation links OpenAI's web search puts into its answers: each
step with web search on reads its answer through `proof_check.output_text(cited=True)`, which takes out every
`url_citation` annotation's span and any markdown link to an annotation's own address, by that fixed rule on the API's
own markers, never by reading the model's prose (any other link still refuses the whole answer).

*Where you hold it* (TRUST.md #159). Asked only where it matters: the badge's setup says whether what proves it
depends on where its holder holds it (`by_place`, the setup AI's judgment per badge, read strictly as a bool;
`public_badges.by_place`, schema version 16; `SETUP_RULES` 10 sets every badge up again for it). It is
false when one body grants it for everyone wherever they live, when no one formally grants it, or when the badge's own
name already fixes where it is granted (then its research and setup are about that place's own body and documents); no
list of places or bodies in code decides it. Only for a badge whose setup is done and says true (`BadgeBook._by_place`)
does anything below happen; otherwise the card asks nothing about location, no place is researched, required or sent
(`public_set_place` refuses, `public_place_gate` lets the check go), and a setup that says false drops any place its
applications held. Where it does, an application waiting for proof carries
its applicant's own place (`public_badge_apps.place_country`, `place_region`; schema version 15): a country, an ISO 3166-1
alpha-2 code the published world list knows (`badges.place_country`), and, only where that country's own research says
the status is granted region by region, a region picked from the names that research gave (`region_listed`,
`region_problem`: letters in words, at most 60 characters). The card asks for it first ("Where do you hold it?", a country
select starting on the country the person shows on their own info, `DemoSession._shown_country`, never guessed from
anything else; then "Where in <country> do you hold it?" from the region list), with nothing to send until it is said:
`BadgeBook.public_proof` itself refuses proof for such a badge with no country (`PLACE_PROBLEMS["first"]`) or a region
still to pick (`["region"]`), whatever client sends it. A change of place starts `place_at` again, drops why the last
proof was sent back as not showing something and which items (judged against the old place's checklist), and counts in
`place_moves`: at most `PLACE_CHANGES_PER_DAY` (6) a day per application (`PLACE_PROBLEMS["changes"]`). The
tap and the person's main agent (`set_badge_place`, exactly ref, country and region) both call
`DemoSession.badge_public_place` (`BadgeBook.public_set_place`). For each (badge, country[, region]) first asked for, the
proof-check AI researches, with web search, what proves the status there (`DemoSession.badge_places`,
`proof_check.place_request`: the badge's name, its kinds, the country and the region, nothing else, let out only through
`Warden.exit_place_request`, with no Belong-wide daily cap: one application can have at most `PLACE_CHANGES_PER_DAY`
places researched a day; `read_place`: granted there ("yes"), not tied to any country ("anywhere": a status no country
grants, such as a standing on a site or within a group, which shows the badge's own words and is never refused for the
place), granted in some places but not this one ("no"), whether by region and the region names (2 to 80), and for
a place that is done its own line, 2 to 5 checklist items, 1 to 4 documents in that place's own names, its local name in
its own script allowed beside the English, and the number or register phrase, read strictly with no link), let through
only by `Warden.exit_place_research` (the setup's fixed text rules; a failing register phrase or document is taken out
alone) and kept once for everyone in that place (`public_badge_places`, `public_place_done`), redone when
`SETUP_RULES` changes or the badge's setup is redone. Until it is done the card says only "Looking up how it's verified there." (none of the badge's own words, list or proof fields), and that application's check waits for it
(`public_place_gate`). What the research says shows the moment it is done (the owner's choice: no wait, so a card may
show at once a place someone else had looked up before), and a region is accepted only once its list shows to them; a
check whose place turns out "no" or still asks a region goes back to waiting for proof with its proof dropped
(`public_place_gate` "back"); once done
the card shows that place's line, checklist, documents and register in place of the badge's own and its where list, and
the check is sent the place, its documents and register, with that place's checklist and no where list
(`proof_check.examine_place`, `Warden.exit_examine_place`). A place where it isn't granted says so in fixed words
(`PLACE_PROBLEMS["not_granted"]`) and takes no proof from there; research that fails `PLACE_TRIES` times leaves the
badge's own words, and is researched afresh after `PLACE_RETRY_HOURS` (6). A setup left with none for good drops that
badge's research notes from memory, so its retry after `SETUP_RETRY_HOURS` researches it afresh. The place is the applicant's alone: on their own card and their own agent's context only, never on
anyone else's phone, the presenter's log, the admin panel or a receipt, and dropped (a trigger) once the application is
held or closed. Code fixes only shapes and counts; which documents, which regions and whether a country grants by region
are the AI's, per case. The card in "proof" says what to send first
(`send_words`: the line), then offers only what the badge takes: an upload only for kinds a photo shows (`PHOTO_KINDS`), a
number field only for a register, a link only for a code on a profile; never answer fields, and answers sent as proof are
refused for every badge. A held badge says how it was proven (`proven_line`).
A refusal for a `badges.RESEND` code (not shown, unreadable, wrong kind, expired) sends the
application back to "proof" with that code (`again`, fixed words `AGAIN` on the card), until the `RESEND_MOST`-th, which
closes it as `RESEND_SPENT` ("tries"); every other refusal closes it (`public_check_decide`). A closure in `APP_FINAL`
(not genuine, tries run out) stands until its retention deletes it: asking again starts nothing and it can't be dismissed
(`public_ask`, `public_leave`; nothing that is over can be left, a refused ask included, so its answer stands); after any other closure asking again starts afresh, carrying over `wrong`. Asked for a
badge they already applied for, the reply says where it stands and what to do next (`main_agent.badge_already`). Each time
one of their applications moves on, their agent says so once in their own main chat in fixed words, with its card where
the chat draws cards (`DemoSession._badge_progress`, `main_agent.badge_progress`: proof sent and being checked, held, sent
back in the card's own words, a badge they waited for now open); one that closed, with its reason and no card
(`main_agent.badge_closed`, also after the daily update). Audited by A29 (the line
shown and kept, by the audit's own rules, and the same for everyone; questions shown or kept, and answers as a kind in a
row, a review request, a made badge or a holding, always a finding; `short`, `late` and `proven` against its own copies;
each badge's severity, rules version and reason for review; no count table) and A30 (setup requests as a made badge's
name, kinds and a fixed severity; an answers request kept is always a finding; `again`,
`short`, `misfit` and `wrong` against the audit's own rule; the applications table's exact columns).

### 6.2 Your main agent (the chat icon in the top bar)

- **One chat that can do what the person can do.** In the web app it is the screen the page opens on, full screen on
  every layout, with the menu (Profile, Settings, Account, Receipts, Dashboard, Log out) in its top bar; the dashboard
  (the Belong and Found tabs, their listings, matches and chats with matches) is a menu item away and shows the same
  account, its own Concierge docked beside it. The dashboard is optional: everything the phone holds works in the chat by
  taps except chats with matches, which still open on the dashboard's Found, posting the same `POST /me/do/<action>` the dashboard does (no other action, no other view key). A listing the
  agent opens shows in the chat as a card with its profile (Start matching while it is a draft), once, under the latest
  reply naming it, and any other listing an entry of the chat is about (a notice of it, its agent's words) the same
  way, under the latest such entry; Open unfolds it in place to its matches, questions and settings (close matches, active, delete
  after an in-card confirm). Every other open item (a match waiting on them, a question, what's offered to change, a
  show request, the agent's question about opportunities, an opportunity card, the suggestion) shows once, from the
  phone's current view, by one rule (app.js `chatItems`): under the latest entry of the chat that refers to it (an
  entry about its listing, or the question itself), else in a block at the end. A match: Say yes / Not now (`decide`),
  then its live status (waiting, introduced) while the page is open, never who said no; a question: its buttons or ages
  (`answer`), in the Warden's words; the question about opportunities: Yes, show me / No thanks (`opportunity_ask`);
  an opportunity card: its missing wishes picked from what that listing shows, then Interested (`take_opportunity`)
  or Not interested (`dismiss_opportunity`); the suggestion: Start a listing (`suggest_ask`) or Dismiss
  (`dismiss_suggestion`). Interested says a match was sent only when the new listing's match really went out, else
  that the listing was made from their info; a wish picked on the card goes on that listing as shown, and says so. A listing's notices say what arrived and point nowhere else ("Belong found someone for this
  listing."), so they are true in the chat and on the dashboard alike. On the demo's phone it is opened from the chat icon beside the profile icon on every screen. Its conversation is kept per
  person, on their phone only.
- **Connected to the listing agents, not replacing them.** A new listing is started (`new_listing`) and the request
  goes to that listing's own agent (`agent_message`), which writes it and is held to `build_draft`; a change to a
  listing is passed to its agent the same way. The main agent never writes a listing itself. What it passes on shows
  in the listing's chat as passed on by the person's agent, and only what the person typed to the main agent counts as
  their own words there (`DemoSession._typed`), so its model's words never make a wish a must.
- **Made only from what the person said it is for.** A message of the plain shape that only asks for a listing or a
  public badge to be made, saying nothing of what for (`main_agent.bare_ask`: a fixed rule on their own typed words that
  turn, no list of activities: words for asking, helping or making, words like "a", "new", "public" or "another", the
  noun, and at most "please", "for me" or "to my profile" after it), makes nothing whatever the model calls:
  `create_listing` and `apply_for_badge` are refused in code (`DemoSession._main_ask_what`), the reply is one fixed
  question (`main_agent.WHAT_FOR`), and the model is told to ask, never to take it from their info or listings. A yes
  to the agent's own question after a message of theirs that did say what for isn't bare (`main_agent.bare_turn`). For
  any other wording the model is only instructed to ask (`MAIN_SYSTEM`). Their next message that says what for goes on
  as usual (TRUST.md #156).
- **Through the same methods as the person's taps**, so every Warden check applies unchanged: pause, resume
  (`set_active`) and delete (`delete_listing`) a listing; add to and take out of their info by Your info's own rules
  (`your_info.items_from_model`, `removals_from_model`); their settings and Opportunities on or off (`set_settings`,
  `set_tab`, suggestions too); a listing's details shown or hidden (`set_visibility`, through
  `ai_request_shown`: a sensitive detail only asked for, its Show it put on screen for their tap); a listing's close
  matches (`set_prefs`, the app's one switch); Belong's questions answered with their answer (`answer_followup`); an
  opportunity let go (`dismiss_opportunity`); an item of their info shown, hidden or changed (`set_info_visibility`,
  `edit_info`).
- **Anything that reaches another person is their own tap.** Answering a match, taking an opportunity, starting
  matching and answering a question about also offering something (`main_agent.REACHES_OTHERS`) only put that card in
  the chat with its buttons (`decide`, `take_opportunity`, `submit`, `answer` stay the person's taps); the reply is then
  the tool's own fixed words, that the card waits for their tap (`main_agent.HELD`). Belong's other questions (close
  matches, an age range) are the listing's own preferences, answered with their answer (`answer_followup`), re-checked
  by the Warden and live at once on a live listing. Where the chat draws no cards (the demo's
  phone), the tools that only put a card on screen are refused in fixed words (`main_agent.DRAWS_CARDS`).
- **It shows anything on request.** `show_cards` puts a card of a fixed kind (`main_agent.SHOW_KINDS`: profile,
  listings, listing, matches, questions, opportunities, connections, receipts, settings) under its reply, as
  `{"kind", "id"}` with an id only of their own (`card_ok`); the page draws it from the current view by `chatItems`'
  rule, each thing once, under the latest reply referring to it. The model is told what was put on screen and replies
  in plain text (the page also draws any markdown as plain text, bold kept). A card whose thing has gone is no longer
  sent (`chat_cards_kept`), and the Warden lets the view out only with such cards (`app_cards_problems`). Without a
  model, a message that plainly asks to see one (`show_asked`: a word for seeing, a word for changing before what its
  card changes, or a question whether there is any) shows that card instead of starting a listing; one that names one
  of their own listings by its title, or (with no listing open) an item of their info by its label, in such a shape or
  with a word for starting matching, pausing or resuming (`named_asked`, read only against their own phone's titles
  and labels), shows that listing's matches or questions, its card (which holds those buttons) or their profile; one
  that asks for the chat with a connection by first name ("open my chat with ...", `connection_asked`, read only
  against the first names of the people they are connected with) shows that connection's card with Open chat (all
  their connections when several share the name); and
  a message that only asks to start a listing (`start_asked`), with nothing or a new listing open, is asked what it's
  for, starting nothing yet. On wide screens, while nothing is open beside the chat, its place lists a few suggested
  messages (`promptList` in app.js): first their own, built on the page from their own view by fixed rules (a listing
  by a title of its own, never a stand-in like "New listing" (`own_title`): the open one, then those waiting on them;
  its new matches or questions when live, resuming when paused, starting matching when ready, else editing; an item
  of their info by its label, shown and not sensitive only, never a value), then the fixed ones, leaving out only
  those their own already cover; a click sends it at once, as if typed. Above them, only while something waits on the
  person, a "Notifications" list (`notifications` in app.js) holds one row for each thing their own view already marks
  with a red dot or that waits on them, from the same functions as the dots: a match or a question from Belong waiting
  on a listing (by that listing's title as their phone shows it, never the other person), a connection's chat with new
  messages or a new connection (by that connection's first name as Found shows it), public badge applications waiting
  on their proof, and, with opportunities on, one not yet on their screen on this visit. Each row shows a fixed
  statement of what happened ("You have new matches on" a listing, a listing "has a question for you", "You have a new
  message from" a first name, how many of their badge applications wait on their proof, "New opportunities"), counting
  only their own things, never the other person or a number of people; a click sends separate fixed words like a
  suggestion ("Any new matches for" the listing, "Open my chat with" the name, "Show my badges"), left out of the
  suggestions while the row shows and answered with or without a model. The rows stack full width, the red dot first,
  apart from the suggestion chips, at most five, the most waiting first; the list stays above the side panel while that
  has the suggestions' place ("Waiting on you" alone can't be closed), and each row goes by itself once what it came
  from is answered, read, sent or seen.
- **Only their own.** Every listing, match and card a tool names must be one their own phone shows; anything else is
  refused with a short reason. The model is told only their own phone's view (`main_agent.context`: their listings
  with every detail shown or hidden, options and Belong's questions; their info and settings; their matches in every
  state and connections by first name, listing, status and the Warden's reason, never a message between two people;
  their opportunity cards and receipts count), as data after its instructions. Its reply never claims what didn't happen: when a tool was refused or did less than asked, or the model
  refused, stopped after its rounds or couldn't be reached, the chat says what was and wasn't done in fixed words
  (`main_agent.reply`).
- **Where facts go.** With nothing open, the chat is about the one listing its last reply started or passed a message
  to (told to the model as data); what the person says about themselves or who they want then goes to that listing
  through `message_listing` (its own agent, `build_draft`), and a save to Your info goes there too unless the agent
  marks it general (`update_info`'s `general`: about them in general, for all their listings, or asked to keep in their
  info). When more than one listing could be meant, the agent asks which. Each `update_info` value is kept or named as
  not kept with the limit that left it out (`your_info.items_from_model`, `save_result`); new values merge into an item.
- **Without a model agent** (at the start of the turn) it starts a new listing from the message and says so, except
  that a plain yes or no answers the question it is waiting on: the suggestion it asked about (that turn only), or its
  question about opportunities (that turn only, with no listing open, and only a message that is the answer and
  nothing else: "Please find me ..." or "No, I want ..." starts its listing as usual). A model
  that can't be reached part-way starts nothing, and the listing agents stay as they are.
- **A single-phone page** gets only its own phone's state, from its GET and from every POST (`?phone=`).
- **The first sign-in** opens the main agent on a fixed greeting (`main_agent.greeting`) that asks where they live,
  what they do, hobbies, skills and languages, as much or as little as they want; what they answer goes to Your info by
  its own rules (`update_info`, or `your_info.items_from_rules` without a model). Its icon shows the phone's red dot
  while it has a message they haven't seen.
- **Opportunities hidden until asked.** Opportunities aren't shown anywhere (the Belong tab, the web app's chat) until
  the person says yes.
  When a card would pass for them now, the agent asks once per word of their own shown info (`main_agent.ask_text`:
  fixed words, their word, their place, "many people" only when the Warden's Demand backs what one listing behind it
  looks for in that place, otherwise "some"). The place is one of theirs that every listing behind it shows it is near
  (`your_info.near_place`, the Warden's `ask_near`). Working it out shows no card and counts nothing
  (`Warden.check_opportunity`); the question goes out only through `Warden.exit_opportunity_ask` (at most one a day)
  and is audited (A11). A yes turns opportunities on; a no keeps that word from being asked again. Turning them on in
  Settings is a yes too; turning them off there after having them on ends the questions for good.
- **Their own scope.** What they tell the agent about which opportunities they want becomes fixed kinds of filter on
  their account (`preferences.scope_from_model`): words of what the other listing looks for (only, not), its shown age
  band, its shown gender, how it shows it meets, the distance to its shown place, and the values of a detail it shows.
  Applied strictly in code before a card is made, in the search before it cuts to the listings tried (`your_info.looks`'
  keep; `preferences.keeps`, handed only `Listing.shown()`): "only" keeps a
  listing when what it shows says so, "not" drops one when what it shows says so. The agent repeats it back; Your info
  shows it under "Opportunities". Anything else: the agent says it can't filter by that.
- **Display preferences** (`set_view`, `preferences.VIEW_CHOICES`): listings or opportunities first; matches sorted
  (newest, waiting on you, youngest or oldest, nearest, most in common); opportunities by category, newest or age;
  hide opportunities or close matches; a compact match list; reset. The usual layout is the default; it changes only
  that person's phone, and sorting reads only what a match shows.

### 6.4 Your own AI's tools (`belong/mcp.py`, `belong/connected.py`)

- **The endpoint.** `POST https://NAME/mcp`, Streamable HTTP with plain JSON replies (no stream, no sessions), JSON-RPC
  2.0, one message per request, in both of the protocol's eras: the modern one (`2026-07-28`, stateless:
  `server/discover`, the version in `params._meta` and in `MCP-Protocol-Version`, the method in `Mcp-Method`, the tool
  in `Mcp-Name`, all agreeing, else `-32020`; another version `-32022`) and the 2025 one (`initialize` negotiates
  `2025-11-25`, `2025-06-18` or `2025-03-26`; no session id: the token is the identity). Every request but discovery
  needs a bearer access token for this address, else `401` with the challenge that starts sign-in; an `Origin`, when
  sent, must be the server's own. `GET` and `DELETE` answer `405`.
- **Exactly what the person's phone can do, for their own account.** `account`, `receipts`; `listings`, `save_listing`
  (an `update_listing` call that changes only the details it names, through `agent_llm.build_draft`, the AI acting as
  their agent, the person's own words in `person_message`: `demo.ai_merge` puts every detail the call leaves out back
  in as it is, built-in, open or sensitive, shown or hidden, after a change of kind only what is about the person and
  never a sensitive detail (`agent.carry_over`'s rule), which then goes and is listed in `removed`; a built-in listed with no value keeps it; a detail goes only when the call's `remove` names its key, never one it also
  saves, never the kind or an account fact, and only on a listing that exists; the reply's `removed` lists the keys of
  every detail the save took off, held by `Warden.exit_ai_reply` (`ai_removed_problems`) to keys the listing carried
  in the account's own view before the save and doesn't after, and audited again by A20 with its own copy; Belong's
  own agents' `update_listing` still replaces the draft each save), `set_visibility`, `offers`, `set_listing_options`, `start_matching`, `pause_listing`, `more_matches`, `withdraw`;
  `matches`, `match`, `answer`, `match_card_refresh` (for the match card), `questions`,
  `answer_question`, `connections`; `thread`, `send_message`, `react_to_message`; `settings`. Each runs the phone's own
  action (`server.ACTIONS`, slot from the token) or one of the few methods only an AI needs (`ai_save_listing`,
  `ai_request_shown`). `tools/list` lists only what the connection's scopes allow; another tool answers `403`
  `insufficient_scope`. Not offered: Your info, the main agent, suggestions and opportunities, badges, username, sign-in email,
  passkeys, log out, delete, Connected AIs, plans and the ID check: no tool reaches payments.py or Stripe, so paying
  and getting verified stay on the person's own phone (TRUST.md #108, #120). `start_matching` follows the phone's button
  (`agent.ready`, defined by `agent.still_needs`): a draft that isn't ready is refused naming what it still needs
  (`schema.START_NEEDS`'s fixed phrases, `schema.NEED_ANSWERS` while the AI's own save still has questions in
  `ask_first`, as `START_RULE` tells it), which every listing the AI reads carries as `still_needed` while it can't
  start; an entry the Warden refuses comes back with its own reasons, as the phone shows them.
- **Only the phone's own view goes out.** The account comes only from the checked token (`mcp.account_of`). Ids are
  read against that account's own view, so another account's read as missing. Each reply is a projection of
  `phone_state(slot, effects=False)` (reading for a tool changes nothing on the phone) checked by
  `Warden.exit_ai_reply`: the view must be the token's account's, and every value must be the view's own at the place
  `AI_REPLY_SHAPES` maps it to (position and value), other people's words only under `other_shown`, `reason`,
  `question` and `thread`, nothing shaped like a token. The person's own hidden details are included (their AI helped
  write them); nobody else's ever. Refusals go through `exit_ai_error`: the tools' own words, never a text of the
  shared list of details in use (a name in use another way gets the phone's wording, "Use another name"). leaks.py
  audits every reply again (A20).
- **Shown and hidden.** On a draft, hiding, and showing a detail that isn't sensitive, apply at once; each detail the AI
  makes shown leaves a receipt and a line in the listing's chat. On a live listing, as on the phone, a change (a save or
  a shown or hidden choice) changes only the draft until `start_matching` makes it live: every listing reply carries
  `changes_not_live` and, while it is true, a fixed note (`Warden.AI_CHANGES_NOTE`) saying matching still uses the
  listing as last started. A sensitive detail is never shown by the AI: it waits on the person's phone (a cream panel,
  "Show it" or "Not now", 30 minutes) and only their tap shows it (`confirm_shown`); a `set_visibility` or `save_listing`
  that leaves one newly waiting adds the fixed line that the person confirms it in the Belong app within 30 minutes, and
  a `set_visibility` that couldn't set some of what it asked (a detail not on the listing yet, a wish, always shown, or
  the age band, fixed) says so.
- **Next steps in the replies (TRUST.md #171).** Fixed words the Warden holds (`AI_REPLY_SHAPES`; leaks A20 keeps its
  own copies) tell the AI what comes next: `answer`, `match`, `matches` and `connections` carry `connected_note`
  (`AI_CONNECTED_NOTE`: offer a chat link, get one only once the person says yes) only while a match that reply itself
  carries is connected (so a filtered `matches`, or an answer about someone else, never carries it for a connection
  elsewhere; `connections` items carry their `state`); a `start_matching` reply whose listing is live carries `AI_MATCHING_NOTE` (matches come over time,
  and Belong can't message the AI first: call `matches` when the person asks what's new); `matches` and
  `match_card_refresh` carry Belong's questions about the listings (the `questions` tool's shape); and listing replies
  carry `has_profile` (the phone's own rule, `DemoSession._has_profile`). The server's instructions say the same, and
  keep "ask before every answer, message, comparison, start of matching or change to what is shown". `chat_link` is
  annotated not destructive (it changes nothing of anyone's) but open-world.
- **Messages.** Allowed once connected. `Warden.exit_ai_text` refuses a message holding, word for word, one of the
  person's own hidden values (4 characters or more, with a letter) or a value the AI made shown in the last day.
  Characters a phone never shows (tag, zero-width, bidirectional) are taken out of messages and shown text, from the
  AI and the phone alike.
- **The compute puzzle, per new listing.** A connection that isn't known (§2, "Your own AI") solves a puzzle for each
  listing it starts (`doors.pow`, its exit `Warden.exit_ai_puzzle`): the AI sends `challenge:counter`, or the person
  opens `solve_url` (`/puzzle`, their own browser solves it) and the AI sends the challenge. Changing a listing needs
  none; known AIs skip it. The puzzle's fixed text says nothing is saved yet, that the same `save_listing` goes again
  with the answer, and what the AI tells a person who solves it in their browser.
- **Limits.** Plans' allowances never apply to the person's own AI (it isn't Belong's model). Per account: 120 calls a
  minute, 30 writes a minute, 60 saves and 60 answers an hour, 30 messages a minute, 6 withdrawals an hour; per listing:
  6 starts and 6 pauses an hour (making a live listing's changes live is a start; a draft save counts only as a
  save); per connection: 10 new listings a day. A full window's refusal says when to try again: in a minute, or in an
  hour.
- **Restarts.** Accounts, listings, matches, messages and connections stay when the server restarts. The
  connector's own instructions and `account`'s note say so.
- **Match cards (MCP Apps).** `matches`, `match` and `answer` carry `_meta.ui.resourceUri`, the address of one fixed
  card (`text/html;profile=mcp-app`, from `web/match-card.html` with the design tokens written in): `ui://belong/match-card-`
  and the first 16 hex digits of its text's SHA-256 (`Warden.ai_card_uri`, made at load), so hosts that keep a card by
  its address get a new one whenever it changes. It is listed by `resources/list` and read by `resources/read` with a
  valid token. A `matches` reply carries the person's live listings (`listings`: id, live, active, and their shown
  details only, never a title, which could be a hidden headline) and a fixed `note` saying the matches are already on screen where the app shows Belong's cards, so the AI
  says one short line instead of repeating them. A host that supports the extension draws the card with the tool's
  result: one block per live listing (named in sentence case by its shown headline, else seeking, else, for dating,
  whom it would like to meet; "Matching" or "Paused"), each with its matches as rows, those waiting for an answer first,
  then connections, then the rest (first name, the Warden's "Verified" or "Not verified" as the view carries it, "Close
  match" in a neutral caption, the reason in full, wrapping, after up to three shown details it doesn't already say, the
  rest of them under a native "More" toggle that stays open when the card draws again, age bands with an en dash, a
  small Yes and No), or "Still matching." for a live listing with none ("No matches yet." for a paused one); Belong's yes-or-no questions about a listing sit under it with a quiet Yes and No (`answer_question`
  through the host, else the person's own message "Yes to Belong's question <id> on listing <id>."), other questions
  say "Ask your AI". A connected row has a small secondary "Get chat link", which sends the person's own message "Get me
  a chat link for match <id>." (`ui/message`): their AI gets the link with `chat_link` in the open, so the link never
  passes through the card. A result with no live listing draws "Nothing is matching yet." alone; an answer the AI gave
  that names no match (a no) draws "You said no." and asks for nothing more; a refused call draws nothing and asks the
  host for no height (`size-changed` with height 0). The grid's tracks are `minmax(0, 1fr)`, so long lines never push Yes,
  No or a state off a phone-width card; at 380px wide or less each row is one column, its buttons wrapping under what it
  says. Each outcome is also written to a visually hidden `role="status"` line outside the redrawn rows, in the card's
  same fixed words, a new match by count alone. If the host hands it no result within 2 seconds of loading, the card asks for
  its matches itself. What the person does in the card (an answer, a start), a refusal of its start, and a connection it
  sees are told to their AI with `ui/update-model-context` in fixed words and Belong's ids alone (with "The Belong card is
  on screen."), never anything another person wrote; nothing is sent in the person's name for it. Yes and No call `answer` through the host, waiting up to 8
  seconds; if the host refuses to run it (an error), the card sends the person's own message instead (`ui/message`,
  "Yes to match <id>.", fixed words and Belong's id alone, never anything the other person wrote) for their AI to act
  on, and the row says "Sent to your AI"; a host that is only slow gets no message, its late result still lands, and
  the row's buttons (a question's, Start matching) stay off until that same call settles, with no timer of its own; a
  refusal from Belong sends nothing, shows one fixed line on the row ("Belong didn't take that."), and
  tells the AI "Belong refused the answer to match <id> in the Belong card."; a person's own message the host wouldn't
  take says "That didn't reach your AI. Try again." `answer_question` takes only an answer of its question's shape
  (exactly `{"yes": true|false}`, or an age range's whole-number `min` and `max`); anything else is refused and the
  question stays.
  While on screen it calls `match_card_refresh` (marked `visibility: ["app"]`, so hosts keep it from the model; no
  arguments; all the person's own matches and live listings; 20 calls a minute), at once when it becomes visible, then
  after 30 seconds, doubling while nothing changes up to 5 minutes, and stops 15 minutes after it was shown (then it says
  "Ask your AI for your matches to see the latest." and starts again, with one refresh, when it becomes visible), when
  it is hidden, or on teardown; a refresh that returns no matches and no listings while the card showed some draws "This
  isn't on Belong anymore. Ask your AI for your listings." instead of closing each match, and stops; one call at a time, 15 seconds each before it counts as refused. A card opened
  from one match keeps to it (its own first look stands in only until the tool's result comes), and one opened by a
  `matches` call for one listing or state keeps to those (`ui/notifications/tool-input`). The address names the
  text, so after a change a host still holding the old address gets nothing until it lists the tools again. It sets its own policy that loads and
  connects nothing, writes only text, and asks the host for no network (`_meta.ui` holds only `prefersBorder`). Every
  read passes `Warden.exit_ai_card` (an address that names its text, the same text for everyone, nothing of the
  reader's view, no way to reach out); leaks.py audits it again (A20f). Hosts without the extension read the tools' own
  text, complete on its own.
- **The listing's profile as a card.** `listings`, `save_listing`, `set_visibility` and `offers` link to the same one
  card, so a host that supports the extension draws the listing's profile on its own whenever a listing is made,
  changed or read, from that tool's own reply (`start_matching` and `pause_listing` don't: their replies hold no
  profile). The card tells the two screens apart only by the result it is handed (a `listing` or `listings` alone is a
  profile; `matches` or a `match` is the matches screen), else by the tool that opened it (`hostContext.toolInfo`),
  else by that call's input, and keeps to the screen it began with. A listing with no profile yet (`has_profile` false,
  the phone's own rule) draws nothing: a result whose listings have none draws no card at all and asks the host for no
  height (as a refused call does), and the AI is never told a card is on screen then; a result with no listing draws
  "No listings yet.". The profile is the phone's: "Hi, I'm" and the first
  name, the age band, the shown details as first-person sentences (dating: whom they'd like to meet; else a shown
  headline, else what they're looking for and, when it differs, what they are to that person; how they'd meet; each
  open detail by its name and whose it is), every other shown detail as a labeled fact, hidden details only in their
  own red band ("Other people never see this", the Hidden badge, "Used for matching, never shown"), a detail waiting
  for the person's tap named under it ("Waiting for you to confirm in the Belong app: ...", with no way to show it from
  the card), and where it stands ("Ready to start matching", "Still needed: ...", "Matching", "Paused", "Your changes
  aren't live yet"). Its one primary button (the first listing that can start; any other gets a secondary), Start
  matching, shows while `can_start_matching` and not live, or Save changes while a live listing's changes aren't live,
  and on the person's click first calls `listings` for that listing: if what comes back differs from what is drawn (or
  nothing comes), it starts nothing, draws the listing as it now is ("Your profile changed. Check it, then start
  matching.") and waits for another click, and a listing Belong no longer has reads "This listing isn't on Belong
  anymore." with no button; otherwise it calls `start_matching` through the host (off while the calls are out); a card
  of that one listing then becomes its matches card (the listing's block, "Still matching.", refreshing as a matches
  card does), any other draws the whole profile again from `listings`; Belong refusing it shows "Matching didn't start.
  Ask your AI why." and the button stays, and the AI is told it was refused and to call `listings` to see why; a host
  that refuses the call gets "Start matching listing <id>." as the person's own message (`ui/message`). A profile card
  never refreshes; with no result within 2 seconds it calls `listings` once (the listing its call named, else all).
  Each of these replies carries a fixed `note` (`Warden.AI_PROFILE_SHOWN`, held exactly by `AI_REPLY_SHAPES`, its own
  copy in leaks A20), and the tools' descriptions and the server's instructions say the same, so the AI says one short
  line instead of writing the profile out as a table. The card follows the MCP Apps standard alone (`_meta.ui`,
  `text/html;profile=mcp-app`), which ChatGPT draws too, with no Apps SDK `openai/outputTemplate` alias beside it.
- **Matching while only an AI is connected.** Every tool call wakes the real accounts' ticker (`server._nudge`, handed
  to `connected.Tools` as its `tick`), whose next beat (`server._beat`) runs matching with the session's lock let go
  while it computes; the call itself never runs matching or waits for it (TRUST.md #131).
- **Try it.** `python3 tools/mcp_try.py` against a local server, the MCP Inspector, or `/connector`: a chat window that
  plays an AI and does everything else for real (registration, Belong's sign-in page, tokens, `/mcp`, the match card in
  a sandboxed frame with the page as its host); only its replies are played, by Belong's own agent turning a message
  into one tool call (`/api/connector/think`, `connector_demo.py`), and it solves the compute puzzle for each new listing
  itself (README).

### 6.3 The message channel (retired)

The message channel (a person using Belong entirely by sending it messages from an address) is gone: its code, its
page, its routes and its switch. Nothing sends or reads a channel message, and its old paths answer 404 as unknown ones
do. An address an account confirmed while it ran is kept in that account's row as it was; nothing is sent to it. An
account's email address is the name it signs in with (§2, "Signing in").

## 7. Warden agent checks (fixed rules, no AI judgment)

Entry:
- The person has an account: through one of Belong's doors (verified or not), or through the ID check, which only
  a verified person has passed (`account`).
- The account's facts are what the listing says, stated or checked: its age band is the person's, and a gender it
  carries is the account's (none for an account with no gender). Bringing a live listing in line with new verified
  facts goes through `recheck_account`, never held back by the daily update limit.
- Listing matches the schema: built-ins take their fixed forms (kind, format, travel, who and what
  ages for dating) or short plain text; open details pass the one entry rule (§4); intimacy only on
  dating listings; sensitive fields default to hidden.
- Intent, shown free text and open details pass the specific-person check; nothing shown, a first name
  included, claims what the ID check or Belong vouches for ("verified", "KYC", "ID checked"), so nothing
  passes for the badge.
- No cap on a person's live listings; each new one counts against their listing updates for the day.
- Rate limits on listing updates (per listing, and per person across their listings). An update to a live
  listing that only turns something off (questions, close matches, or matching itself, by pausing it) and
  changes nothing else is never refused by them, nor counted; it is checked and receipted like any update.

Exit:
- Output matches the Introduction schema exactly.
- Every field in each view is marked shown by its owner.
- Reason fields are shown by both, each built-in one of those a reason has a sentence for; open-detail
  reasons are exactly the ones both people's shown details give.
- Verified people only holds both ways (each person read from the board), at every exit that pairs two
  people: introductions, close matches, "also offer" questions, opportunity cards.
- Each view carries the badge for the person it shows, "Verified" or "Not verified", as the board says.
- Holders only holds both ways, each person's badges read from the board, at every exit that pairs two people, with
  its crowd at first issue (`holders_only_met`); asking for a badge needs holding it (part of `listing_schema`); a
  batch of badge changes changes only people's badges (`held_changed`).
- The badge dashboard's reply to an issuer has exactly its keys, counts only floored, no account, token or code
  (`exit_badge_counts`); an accept screen's badge exactly its number, name, issuer name and description
  (`exit_badge_offer`). Neither writes a receipt: an issuer's visits and opening an invite are recorded nowhere.
- A hidden field the Matchmaker says it used is hidden by one of the two, shared, and had by *k*
  other people (§6).
- Reason text references only reason_fields; no hidden values appear (string check), nor a hidden
  open detail's name or steps. Reasons are made of fixed sentences, so the checks read only the
  strings that fill them (what people wrote); anything else is read whole.
- A reissue after either listing changes gets the same checks; if it fails them, it is reduced (no
  reason, only fields that pass every check on their own), never left standing with something since
  hidden. Once one of the two listings is deleted, every reissue is reduced, and the deleted
  listing's view keeps only what it already had and the other still shows unchanged.
- A listing id is one listing's for good (entry check `listing_id_owner`): never another person's,
  and never accepted again once its listing is deleted, so a reissue reads only the listing the
  introduction was sent to.
- Follow-up questions come from the fixed menu only.
- Approach limits per listing per day (9, best fit first); each ask for more by the listing's own person adds
  another 9 for the next 24 hours, for that listing only.
- The shared list of details in use (§6) is built here, once a day, with a receipt.
- With the Matchmaker AI on (§3, §8.3), each request to it is checked just before it goes, against the board
  as it is then: only what each listing in it shows now and its own description, under labels the Matchmaker
  kept, with no first name, id or hidden text of anyone; a request that fails never goes (`exit_judge_request`).
- Write a receipt: `{check, result, timestamp, hash}`; never the content.

## 8. Prototype scope (Step 2)

Goal: prove that free-text intent matching produces good matches, and that nothing
hidden leaks, built the way the service will run.

1. Generate 300 synthetic people (mix of dating + functional intents, realistic
   hidden fields), written as phrases and open details. A second run gives a quarter of them
   agents that write one detail differently (another name, another scale, one left out or
   hidden), to show that costs matches but never makes a wrong one. Every run holds each listing's
   wishes to the person's own words (§5: each synthetic person types their description and each must
   they have with its value; where their agent writes it otherwise, it asks and they answer yes, so
   every real must stays one); two more sets of three runs give a quarter of the listings that aren't
   dating an agent that adds a must the person never had (quoting their own first words for it; asked,
   they say no), with that rule and without it, to show what it wins back, and with it while that agent
   quotes their no as their answer, to show what a word rule can't win back; a last pair has nobody type
   their musts with their values: their descriptions still say most of them, and the run counts, in
   musts, how many nothing they typed says (`sim.unsaid_musts`), which only their yes to its question
   keeps; with that yes and by values alone, to show what reading values alone would cost on those.
2. Narrow: the structured bounds (`matcher.Bounds`, `narrow.shortlists`): how, where and the same kind of match;
   every listing passing them is a candidate.
3. Matchmaker (`LLMMatcher`, `matching/hybrid.py`, the only one): code keeps the structured bounds; an injected judge
   decides every pair (§3), and an injected embedder orders which candidates it reads first (vectors of the same
   redacted entries and of two fixed parts of each, what it wants and what it offers, each plain text of the entry's
   own values so listings meet by what they say, not by how their entries are built, `hybrid.embed_parts`, kept per
   listing version; every text sent to the judge and the embedder as its writer wrote it, capitals and accents kept,
   with what is taken out found on its canonical form; candidates in order of the mean of cos(focus wants, candidate offers) and cos(candidate wants,
   focus offers), the whole entries' likeness only when the focus listing has neither part (a candidate without the
   main direction's part scored by it below every candidate that has one), less half the mean of cos(focus wants,
   candidate wants) and cos(focus offers, candidate offers) over the parts both have, `hybrid.counterpart_likeness`, so
   a listing that gives what the focus wants comes before one merely like it, or one more seeker of the same thing;
   one request's first places (20) then chosen from the likeliest 80 for variety, each next one by 0.8 times its
   likeness less 0.2 times its highest whole-entry cosine with one already placed, the rest in likeness order, so
   near-copies don't fill the first places, and none dropped (a candidate with no vector as likely as the least likely
   scored one; a vector only orders and never holds a pair back: a focus listing whose own vectors are still on their
   way has its candidates judged in the order without vectors meanwhile; each focus listing's own entry is embedded
   first, the newest first, at the front of the embedder's line, and a request on its way is sent again unchanged while
   its listings are, so its answer is read; vectors are not kept across a restart yet),
   `hybrid.counterpart_order`; each embedding request checked by the
   Warden, `exit_embed_request`, and audited, the texts sent included, A32). Both are models over OpenAI's API (`matchmaker_openai.py`: `OpenAIJudge`, `OpenAIEmbedder`),
   for real accounts and the demo alike, or a self-hosted OpenAI-compatible server by settings only;
   `belong run` uses them by default, and `belong run --matcher hostile` uses stand-ins with no network. Without a
   judge, a failed request or the run's cap reached, pairs wait: there is no rules fallback (audit R7 holds every
   proposal to a request the judge was sent). It is also where a model may decline to match a listing it judges is
   hunting one person (§5): it can only drop pairs, never add one, and can't explain itself to the person. Cost: at
   most 400 pairs a run, the likeliest by that order first across every focus listing (only real people's listings
   are focus listings: the pre-alpha simulated test people are candidates only, handed in from outside as the run's
   focus, so no pair of two of them and no question about one alone is ever sent; round after round,
   the focus listings whose next candidate is likeliest each take their next few, so every one gets its top few before
   any gets more; without vectors, those with the fewest pairs judged first, then the newest), each focus listing's
   pairs in requests of at most 20 candidates, sent only once it has been asked about alone; verdicts kept per pair of
   listing versions (at most 50,000, the least recently used let go first), vectors per listing version as 32-bit floats
   (`vector_store.CompactVectors`, kept outside `matching/` and handed in); the rest wait for the next run.
   `tools/compare_judges.py` measures it against the synthetic ground truth (live, opt-in).
     Which model answers is `models.py` (published): pair verdicts on gpt-6.1-terra (faithfulness to the
     shown text matters most there), and whether one listing alone hunts one person on gpt-6.1-terra too, the
     stronger reasoner (gpt-6-luna only if the key lacks it; a flag stands and nothing asks to clear it, since the
     check may only ever be stricter); the personal agents on gpt-6-luna (tool calls at
     reasoning effort "none"), stepping up only by fixed rules and only to a model that can call tools over
     Chat Completions.
4. Warden exit check as plain code.
5. Mutual yes simulation.
6. Web view to inspect: people, proposals, introductions, and a **leak report**
   (any hidden value that reached an output = test failure; with the Matchmaker AI, every request
   its judge was sent is audited too).

Build constraints that mirror the room:
- Matchmaker module has no network access and no logging of raw data (the Matchmaker AI's judge is
  injected from outside it; what it is sent is a fixed rule and audited).
- Only the Warden module can produce output objects.
- Tests fail on any leak.

## 9. Later steps

- **Step 3 — Verifiable code:** a signed attestation that the running code is the published
  code, reproducible builds, an outside audit of the Warden's rules.
- **Step 4 — Trust and safety + app:** a real ID provider, text-message provider, payment provider and registered
  clients' sign-in in place of the simulated ones; approach limits, consent
  screens, a privacy policy reviewed by a lawyer (what Belong can see, what goes to AI
  providers), closed pilot.

## 10. Open questions

- Which details start hidden: the built-in ones are fixed (§4); an open detail starts shown unless
  the person or their agent hides it.
- Value of *k* for the crowd threshold and the shared list (20 is a placeholder), the list's caps
  and its 7-day wait.
- Certification process for outside agents.
- Whether the crowd of *k* should count verified people only, or weigh accounts by their door: today it counts
  every account (TRUST.md §5, limit 31).
- Model choice for the Matchmaker AI (OpenAI's API today; the tiers in `models.py` are November 2026 defaults,
  to be checked with `tools/compare_judges.py` on new examples before relying on them).
