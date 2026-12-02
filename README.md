# Belong prototype

Belong connects two people, for dating or practical needs, through AI agents, with privacy
between users: nobody can see your profile, find you or learn anything about you until you're a
two-way match, and your hidden details can improve a match without ever being shown to anyone you
meet. It's open source, so anyone can check that.

This repository is the Step 2 prototype from [SPEC.md](SPEC.md). It uses synthetic people
(5,000 in the demo, set with `BELONG_PEOPLE`; 300 in tests and the batch run), with names from
their region, and plain Python.

- **Anyone can join; verifying is optional.** Every account opens the same way, whichever app or AI
  you come from: on Belong's own pages, with a code by text message checked once (one account per
  number; a number is never a way to sign in). Text messages and the ID check are off unless the server
  runs with `BELONG_VERIFY=on` (below, "Run it"); off, accounts open with a compute puzzle instead and
  nothing about verification is offered or shown. It is a weak gate that limits how many accounts one
  actor can make, and the door is never shown to anyone. You
  state your birthday (only your age band, worked out from it, is ever used or shown) and gender at sign-up. Getting verified (a third-party ID check, $3, included with
  Monthly) replaces them with the checked ones. Every match shows "Verified" or "Not verified", in
  the Warden's words only, and each listing can ask for **verified people only** (off unless you turn
  it on, private: nobody learns a listing asks for it). Free gives your agents a daily allowance:
  near it they say so once, at it they pause until tomorrow, and matching, answers and messages carry
  on. Monthly ($9) has a high cap. SPEC §2, TRUST.md #1 and #65 to #74.
- **Any kind of match.** A listing is for dating, which has fixed rules of its own (who each
  person would like to meet, and their ages), or for anything else: a short "looking for" phrase
  and a "you are" phrase, written by the agent ("a fishing teacher" / "a fishing student", "a ska
  guitarist" / "a ska band"), plus whatever details matter to it, which the agent names on the
  spot ("My instrument is cello.", "I'd like their skill to be middle or high."). There is no
  built-in list of activities or details. Two people are introduced only when each one's
  "looking for" fits the other's "you are" and every wish each one shows is met by the other.
- **One vocabulary, from what people already show.** So that agents name the same thing the same
  way, every agent is given a shared list of the details, scales, phrases and places already in
  use, each one shown by at least 20 different people. The Warden builds it once a day from the
  listings alone, nothing hidden or sensitive ever goes on it, and phones never get it.
- **Anywhere in the world, in person or online.** Location is a country plus an optional
  city, and each listing says how it meets (in person, online, or either) and how far its
  person will travel to meet in person (same city, up to 30 km, up to 100 km). See "How
  matching works" below.
- **Several listings per person.** One person can be looking for a tutor in one listing
  and a date in another, up to five live listings. Each listing has its own profile, agent chat
  and matches, and a person is never matched with their own other listing.
- **Asked when it matters.** A new listing starts with exact matches only. If it has no match
  yet, Belong asks once: "No matches yet. Want to include close matches?" A yes turns on close
  matches (one-way: the other person isn't told unless you say yes). Follow-up questions ("Someone
  is looking for an air conditioner repair technician. Would that work for you?", never saying
  who) come with close matches: each listing's gear has one "Close matches" switch for both, and
  Settings has "Always include close matches", off until you turn it on (new listings start with
  them on). The Warden still enforces each on its own. People you've both said yes to appear
  under **Found**, where you can message each other.
- **Chatting with a synthetic person.** If you match with one of the synthetic people, they say hello
  and reply to your messages, written by the AI model (OpenAI's `OPENAI_CHAT_MODEL`, gpt-6-luna by
  default) from only what they'd know, sometimes with a reaction. No key: short built-in replies.
- **The message channel (off by default, simulated).** With `BELONG_CHANNEL=on` (below), people can use Belong
  entirely by sending it messages from an address (`belong/channel.py`, SPEC §6.3; meant for text messages or messaging
  apps later): sign up by writing to Belong (a link to sign up with a code by text message, or the ID check), talk to
  their agent, start matching by replying "start", answer a match with "yes" or "no", and message people they're
  connected with through Belong's relay address. Nothing is really sent: each address has an inbox in memory. The
  demo's channel page, `/demo/channel` (linked from the presenter panel), shows one address's own messages at a time:
  pick phone A, B or any address, write to Belong as it (with a "Sender check" of passes or forged), and answer in a
  thread. Someone registered in the app adds their address at sign-up or in Settings, and it counts once they type the
  code Belong sends to it. A forged message is ignored; TRUST.md #58 to #64 say what Belong's channel messages can and
  can't contain, and #136 what off means.
- **Your own AI.** Belong is an OAuth 2.1 authorization server and an MCP server for a person's own AI:
  add `https://NAME/mcp` as a custom connector (on this computer, `http://localhost:8000/mcp`); the AI
  sends you to Belong's page (`/oauth/authorize`) to sign in or sign up and press Connect, then calls
  Belong's tools, exactly what your phone can do for your own account (SPEC §6.4): listings (drafts through
  the same rules as Belong's own agents), matches and answers, questions, connections and messages, settings.
  Settings, Connected AIs lists and disconnects it. These paths (and `/puzzle`, where your browser can solve
  the compute puzzle a new listing from an AI that isn't known needs) are open without the demo password.
  The quickest check on this computer: `python3 -m belong serve`, then `python3 tools/mcp_try.py` (it
  registers, opens Belong's page in your browser, catches the code on 127.0.0.1, swaps it for tokens, lists
  the tools, reads your account and starts a listing, solving the puzzle itself). With the MCP Inspector:
  `BELONG_MCP_ORIGINS=http://localhost:6274 python3 -m belong serve` (cross-origin headers only for that
  origin; never set it on the VM), then `npx @modelcontextprotocol/inspector`, Streamable HTTP,
  `http://localhost:8000/mcp`, its OAuth flow, and a made-up number like +44 7700 900123 (the code shows on
  screen). A non-loopback address over plain http offers no sign-in: it needs https (Caddy). Moving to another
  name (sslip.io to belong.one) keeps accounts, but passkeys and connected AIs must be added again there.
  Listings still reset when the server restarts. Steps for Claude, ChatGPT and the move to belong.one: "Use Belong
  from your own AI" under "Run it online". TRUST.md #107 to #119.
- **Connector (demo of the real flow).** Off for now: it played an AI connecting through Belong's OAuth, which now
  opens real accounts on the account site, so it is never pointed there (TRUST.md #127). Its page stays in the repository.
- **Admin.** `/demo/admin` (linked from the presenter panel; the account site's `/staff` for real accounts) holds every number behind plans and doors
  (`belong/plans.py`): Free's daily token allowance for a person's agents and its 90% notice, Monthly's
  price and cap, the verification fee, the compute puzzle's difficulty and the text-message limits. Each
  change is checked against its range, applies at once and is a receipt in the log; the panel shows counts of
  accounts only. The running server keeps the numbers in `admin.json` beside the accounts' database when
  `BELONG_DB` names one (as on the VM, where deploys never touch it), else in `out/admin.json` (git-ignored). Payments are
  simulated: nothing is charged. TRUST.md #73 and #74. Its Private badges card shows badge counts and lets Belong
  find a badge by its number and revoke it (holders keep their accounts). Its Words not allowed card adds words to
  the published list for usernames, first names and badges (never one that would refuse an ordinary name), each shown
  masked, each change a receipt without the word; they are kept in the same file. TRUST.md #100. Its People card
  is Belong staff's person tools, on the account site's `/staff` page for accounts marked as staff on the server
  (`python3 -m belong staff add <username>`; see "Belong staff" below): staff sign in like anyone, search by part of a username, open
  one account's card (username, first name, door, plan, verified and how, age band, gender, today's tokens, daily
  allowance; never listings, matches, hidden details, badges, messages, phone number or address), verify it by hand or
  remove its verification, and set its own daily allowance on Free. Every search, open and change is a receipt; the
  person's own receipts and chat say what staff did. TRUST.md #103 to #106.
- **Usernames.** Every kept account has a username (letters, digits and _, 3 to 20, unique ignoring case), chosen at
  sign-up with a live "Available" / "Not available" check, shown only on the person's own phone (Settings and the top
  menu), changeable once every 30 days, and usable to pick the account when signing in with a passkey. Accounts made
  before usernames are asked for one when the app opens. `belong/usernames.py`; words that aren't allowed in
  usernames, first names and badges: `belong/banned.py`. TRUST.md #98 to #102.
- **Badges.** `/badges` is the badge dashboard: a Verified account (signed in on a phone in the same browser, with a
  passkey, a password, Google or a confirmed channel address) creates private badges and makes invite links and codes for them (single
  use, a use limit or an expiry day; switch off, replace, remove whoever holds it through one). It shows each badge's
  holder count floored, once a day, never who. On a phone, an invite link or a code typed under Badges in the menu
  opens the accept screen; a listing's gear can then ask for that badge ("Holders only"), and a match through it
  tells both people they both hold it. Holders-only matching waits for 20 other holders, each holding for a week, who
  could meet the listing, so the demo's seeded badge is the one to try it with. The presenter panel shows
  the code of the demo's own badge, which about one simulated person in eight holds. TRUST.md #84 to #97.
- **Public badges.** Tell your agent in the chat what you want a badge for; your agent picks the badge's name and the
  proof it proposes, and applies for it for you. A badge that doesn't exist yet opens once enough different people
  asked (an admin number, 1 for now) and Belong's review (its review agent with a model, else staff in the admin panel's
  Public badges card) approves it, choosing case by case the proof that fits that badge and whether its kinds go
  together; then everyone who asked has an application. Every public badge is verified: answers to questions are never
  proof, and a badge nothing Belong can verify shows is refused. Send your proof (a photo, two photos together, a register number,
  or the link to your public profile with your one-time code on it) on the application's card in the web app; Belong's proof-check AI (OpenAI with web search, opt-in: `BELONG_PROOF_CHECK=ai`
  with `OPENAI_API_KEY`; off, nothing is granted) decides, and you hold the badge until you leave it. Belong refuses a badge for anything against the law almost
  everywhere or wrong by common sense, and, when the ID check gave your document's country, checks your application
  against it too, which can only refuse more. TRUST.md #141 to #147, #157, #158.
- **Inspector.** `/inspector` shows the batch run (`python3 -m belong run`): every synthetic person,
  proposal, introduction and receipt. Its people are the live demo's first 300 (same ids, same seed).
  **Take over** on a person opens their phone in a small window, so you can answer as them in the live
  demo: their listing is matched like a phone's, what the Warden sends them arrives there, and nothing
  is decided for them until you **Hand back** (above their phone). The presenter panel lists who's taken over.
  Each description is shown as it went live, as in the live demo; anything the batch run's follow-up
  answers added ("Aged 25 to 39.") is marked **Batch-run answer**, because the live demo doesn't have it.
  `python3 -m belong run` then runs the same week again with a quarter of the people's agents writing
  one detail differently from most agents (another name, another scale, one left out or hidden), and
  prints both results: a detail written differently costs matches but should never make a wrong one.
  Then it runs both again with a quarter of the agents of listings that aren't dating adding a must the
  person never had, with and without the rule that a must comes from the person's own words, to show
  what that rule wins back, and with it while those agents quote the person's "no" as their answer, to
  show what a word rule can't win back; and last the second week with nobody typing their musts with
  their values (their descriptions still say most of them; it counts, in musts, how many nothing they
  typed says), with the person's yes to their agent's question and by values alone, to show what reading
  values alone would cost on those musts (TRUST.md #45).
- **[TRUST.md](TRUST.md)** lists every privacy promise with the code that enforces it,
  the test that proves it, what Belong itself can see, and what isn't guaranteed yet. Start there.
- **[SPEC.md](SPEC.md)** is the product spec.

## How matching works

**First, what you want, in your agent's words and yours.** Your personal agent writes down what it
understood as details on your listing, where you can see and change them: the kind of match (dating,
or something else: what you want to meet someone *for*: "I enjoy sailing" in a dating request is a
hobby, not a search for a sailing partner); for dating, who you'd like to meet and their ages
("Interested in: Female, 30–49"); otherwise your "looking for" and "you are" phrases; and any details
that matter, named on the spot: about you ("My instrument is cello."), what you'd like in the other
person ("I'd like their skill to be middle or high.", required unless you said "ideally"), or what
the request needs from both of you ("The tempo is brisk."). It works the ages out from what you said:
"early 30s", "late 20s to mid 30s", "around my age" (one age band either side of yours). When your
words could mean two things (dating someone, and a sport; or just "a partner"), it should ask you
one short question before saving, and "both" makes two listings, each with its own kind. The Claude
or OpenAI agent is told to ask, and to reuse the names and scales on the shared list when it means
the same thing (instructions, not something the code can check; a name on the list can't be reused
with another meaning). The rule-based agent asks when its own readers see two readings, and never
records a kind or an age range it only guessed. It also writes only words it recognizes into
anything shown (words on the shared list, a known place, a fixed choice), and a value about you only
when you say it about yourself ("I'm an intermediate player", "I like hiking", "my level is…"),
never from a wish, a description of someone else (including a value of someone's: "a seasoned crew's
coach"), a value after a comma that starts another clause ("I'm a thrower, a glazer would suit me" writes
only "thrower"), the object of something you do ("I'm leading a weekend group") or a denial ("not", "hardly",
"far from", "neither … nor", "doubt", also over a clause that depends on it: "I don't think I'm…"):
the rest of what you type stays in
your description, and it asks when it doesn't recognize what you want ("What would you like a
partner for?"). The Warden lets what the agent understood in only as fixed choices (no listing can
ask for anyone under 18), and the details it names on the spot only in a fixed form: short plain
words, no contact details, no claim to be "verified", nothing that singles out one person, and
nothing sensitive (religion, health, politics, income and intimacy go only in their own hidden
categories). What you'd like in the other person, and what you both need to share, is always shown.
Nobody can use it to find one particular person, in three layers where the AI only ever adds a refusal.
The Warden's fixed floor refuses handles, contact details, an ex, clues that together narrow to one
person, and two capitalized words in a row in the middle of a sentence, which look like a full name (also with
"van", "de la" or another lower-case name particle between them, or after an initial), unless one of them
is part of the city or country your listing shows or of a place on the shared list, written out whole, the
pronoun I, a word in capitals, a month or a weekday (no list of places, languages or titles). A live listing
keeps the listed places it was accepted with, so a later list never refuses its next update. The Claude or OpenAI agent
also judges from your words and the context (a first name alone, a nickname, a name in lower case): it
saves nothing it judges singles someone out and tells you why, and when the floor refuses two capitalized
words that are really a place or a title, it rewords them and says so. The rule-based agent has no model
and relies on the floor; so does Save draft on the phone, which runs the same rules. The Matchmaker AI
(below) may also decline to match a listing it judges is hunting one person, which can only leave pairs
out. Clues are counted only about the person you're looking for, never your own job or looks (what you
say about yourself, in what you offer or a detail about you, is read as yours, so only a clue about someone
else written there counts): one or two common details of how they look are fine, but the Warden refuses a
place or time where they can be found (where they work or live, a workplace you share with them, someone you
saw or met, "the" and a clock time) together with how they look, three or more details of how they look, or a
scar, birthmark, tattoo or piercing described with where it is or what it shows. A character that shows
nothing never hides any of these rules. A looks word counts only where it describes a person, never a thing. The rule reads
English sentences with a few words for looks, marks, workplaces, homes, meeting someone and people;
anything else is left to the model agent's judgment (its instructions, untested against a live model),
and the rule-based agent has only the rule (TRUST.md limit 26).
Matching uses these details first. Your description is never shown to anyone and is never part of a
reason, but matching does read it: to tell dating from the rest, for who and what ages a dating
listing wants and how a listing meets when those details aren't shown, and as text similarity, which
counts toward a pair's score and orders shortlists (TRUST.md §5, limit 4). A detail you hide never decides a match:
matching then reads your description as if the detail weren't there.

**Then the Matchmaker** ([matcher.py](belong/matching/matcher.py), [narrow.py](belong/matching/narrow.py))
looks at every listing in the same order, using only what people show (and their descriptions, as
above):

1. **How you'd meet.** If both listings are happy to meet online, they can be matched wherever
   they are. If either one only meets in person, both must meet in person, and step 2 decides.
   A listing that doesn't say reads its description ("online is fine" means either; "not online"
   means in person). Only "online only" or "just online" makes a listing online only. Dating is
   always in person.
2. **Where, by travel distance.** Two people in the same city can meet. Two people in different
   cities can meet only if the distance between them is within what *both* said they'd travel:
   Osaka and Kobe (about 28 km) need "up to 30 km" from both; Osaka and Kyoto (about 43 km) need
   "up to 100 km". Someone who doesn't say stays in their own city. Distances come from the world
   city list (`belong/places.tsv`: every city of 15,000 people or more, from GeoNames), each city
   read only in the country shown with it, and are used only when both people show the same
   country: a Cambridge in the United States is never near London. A city the list doesn't know
   there, or a city shown without a country, only matches a city of the same name. Someone who
   gives a country but no city is open to anywhere in it.
3. **What, by meaning.** Dating is compared with dating. Everything else is compared by its
   "looking for" and "you are" phrases, but only with listings that share a word (or the start of
   one, so "repair" meets "repairman") between what one looks for and what the other is, shows
   about themselves or lists as topics; a role word alone ("partner", "teacher") doesn't count.
   This never drops a pair the rules below could accept; `python3 tools/compare_narrowing.py`
   checks it on 3,000 people.
4. **Both must be looking.** Two people are introduced only when each is what the other asked for,
   judged from shown details only. For dating: the gender each would like to meet, and an age in
   the other's range. For anything else: what one looks for is what the other is, and what you look
   for but aren't yourself, they must be (two first violinists both looking for a second violinist
   aren't each other's answer). Two phrases with the same main noun are compared on their other
   words, in any language: "a hockey goalkeeper" isn't "a handball goalkeeper", and at the usual
   exactness two phrases that each say something the other doesn't never meet, whatever they share
   and in any word order: "an evening sketching partner" isn't "an evening baking partner", nor
   "amico di pesca serale" "amico di corsa serale" (a wide net, under 0.5, accepts half of those
   words). And always: every wish each one shows is met by the other's own
   shown detail of that name (the same value, or one of the wished steps; a wide net also takes the
   step next to one). A wish for "any" (or for every step of its scale) says nothing, so it is always
   met and never asks for the detail. An own "any" meets a wish only for a listing that isn't strict
   (exactness under 0.8), and it is never a reason: it says nothing two people have in common. A
   detail the other doesn't show, or names or scales differently, fails a required wish: that costs a
   match but never makes a wrong one. A wish stays required only when you said it: what you typed
   says one of its values; or a save kept it as "ideally", so your agent was told to ask whether it
   must be met, and it quotes your answer from the message you typed next; or it was already a must on
   your draft. One your agent saves as a must that you never said is kept as "ideally", so it no longer
   shuts out people who don't show that detail, though it still fails anyone who shows a value that
   doesn't meet it. At exactness 0.8 or more every wish shuts out who doesn't show it, so a listing that
   exact with a wish you never said is made less exact (0.7) until you answer. It is a word rule, not a
   reading of meaning: your answer counts whatever it says, any one value counts, and a must you never
   put into words is only "ideally" until you say it (TRUST.md #45, limit 28).
5. **Never the only reason.** A pair must also share something both show (where they can meet,
   their phrases, or a detail they have in common) and score well enough without any hidden detail
   (on shown details, and how alike the two descriptions read).
   Hidden details can only raise the score of a pair that already qualifies, and only when at least
   20 other people share them.
6. **Fair ranking.** Among pairs that qualify, a listing that already had introductions today
   ranks a little lower, and one updated in the last day a little higher, so new and quiet
   listings get seen. This only changes the order; it never lets a pair skip a rule. When only the
   demo's phones are matched, their own introductions don't count against meeting each other.

**For dating, a few things worth knowing:**

- **What you didn't say isn't a strict preference.** A wish you didn't make is no wish: any value
  will do. No ages: people within one age band of your own (25 to 39 if you're 30 to 34). If you've
  turned on questions, Belong may ask what ages you'd like, to narrow it.
- **Your gender** (shown as Female, Male or Other everywhere; who a dating listing is interested in shows the same,
  with Anyone for all three) is how people interested in a gender find you. It's an account fact:
  what you said at sign-up (Male, Female or Other), or your ID check's once you're verified, so no agent asks for it: a dating listing carries it by
  itself, and you only choose whether it's shown. You can keep it hidden, but a hidden detail never decides a match, so then only
  people open to anyone can match you, and you may get fewer matches. Without knowing who you'd
  like to meet, Belong can't match a dating listing at all.
- **When a listing records nothing,** for instance an older one, the description is read by simple
  rules: wanting to meet a man or a woman, a boyfriend or a girlfriend, or looking for love is
  dating; "a man with a van to help me move" or "a woman to clean my flat" isn't, and nor is
  selling, buying or giving something away. They read how a sentence is built and a few general
  words (a date, a drink, love), never a list of trades or hobbies: "dating" before a noun leaves the
  noun to say what it is ("a dating romance" is dating, "a dating podcast" and "dating coaches"
  aren't), "dating" before a person asks for them ("a dating partner", "dating women", also with describing
  words first, "dating older men", or a word made from a verb, "dating widowed men"), and in "a man
  with a nose for a bargain" the "for" describes him. Ages work in your own words ("aged 25 to 34",
  "early 30s", "in their thirties", "around 30", "a woman late 40s", "a man, ideally 40s", "a man in
  late 30s", "a 40-something woman", "a woman 40s+", "of thirties or forties"), but not decades that
  describe something else ("a fan of 70s cinema", "a fan of 80s and 90s films"), and what you say
  about your own age ("I'm 34", or "Me: woman mid-40s" in a sentence of its own) isn't read as the age
  you want. These rules are a fallback: what people type has no end, which is why your agent records
  what it understood instead.

**The Matchmaker AI** ([hybrid.py](belong/matching/hybrid.py),
[matchmaker_openai.py](belong/matchmaker_openai.py)) runs on OpenAI's API (the demo's profiles are synthetic)
and is treated as hostile. The rules above still narrow and decide everything hard and exact; the AI judges only
the fuzzy part of each pair they allow (does each give what the other wants, also where two agents named or
scaled a detail differently), from what both listings show and their descriptions, with every first name, id and
hidden text taken out. Its answer is read as verdicts and a number only, the proposal is the rules' own
contract, and the Warden checks it as before. Every request goes only once the Warden's check passes it, against
the board as it is just before it goes (`warden.exit_judge_request`), and is kept and audited again by the leak
report (`leaks.py`, A8; TRUST.md #39 to #44, limit 27).

## Run it

Python 3.10+. Everything runs on the standard library, except the optional Claude-powered
personal agent in the demo.

**To use a real AI agent in the demo** (otherwise each phone falls back to a simple
rule-based agent, and the presenter panel says so): copy `.env.example` to `.env`, put your
OpenAI key in it (`OPENAI_API_KEY=...`), and restart `python3 -m belong serve`. `.env` is
git-ignored. **Which OpenAI model does what** is one small table, `belong/models.py` (published, with its
reasons): mostly gpt-6-luna (the agents' turns at reasoning effort "none", Your info, the main agent, synthetic
people's replies), and gpt-6.1-terra where it pays: the Matchmaker AI's pair verdicts, and its check of whether one
listing alone seems to hunt one particular person, which takes the stronger reasoner (gpt-6-luna answers only if your
key doesn't have gpt-6.1-terra; a flag from either stands, and nothing asks to clear it). A personal agent's turn steps up
after two refused tool rounds in a row, or for a very long message, but only to a model that can call tools over Chat
Completions (gpt-6.1-terra needs the Responses API for tools, so by default it stays on gpt-6-luna and the step up is
logged as skipped). A model your key doesn't have falls back once to the other tier's. Settings: `OPENAI_LUNA_MODEL`,
`OPENAI_TERRA_MODEL` (the two tiers), `OPENAI_MODEL` (pins every agent tool use to one model, and the Matchmaker AI
unless `OPENAI_MATCHMAKER_MODEL` is set), `OPENAI_CHAT_MODEL`. The presenter panel shows the models that actually
answered. The ids are the newest of each tier as of November 2026 (there is no gpt-6.1-luna); check them against
OpenAI's model pages. To use Claude instead, `pip install -r requirements.txt`, set
`ANTHROPIC_API_KEY`, and leave `OPENAI_API_KEY` empty (or set `BELONG_AGENT=claude`).

**Text messages and the ID check** are off unless the server's environment has `BELONG_VERIFY=on`
(exactly "on"; in `.env` locally, or `/etc/belong/env` on the VM, then `sudo systemctl restart belong`). Off is the
default, so a deploy never turns them on by accident: nothing asks for a phone number, opening an account never asks
for an identity document (a public badge's proof may still be a photo of one), no text message code is made or sent, Stripe is never asked for an ID check (Monthly still goes through Stripe), and Get
verified, its fee, the Verified and Not verified marks, verified people only and staff verification are left out of
every page, message, AI tool and the admin panel; their routes answer 404, as unknown routes do. New accounts open
with a compute puzzle each page solves (difficulty: the admin panel's `pow_bits`), under the same caps on new
accounts, and badges are issued from accounts on Monthly. Stored verification is kept as it is, ready for when the
switch is turned on. `tools/build_site.py` reads the same variable for the public website (marked parts:
`<!--#verify-->`, `<!--#noverify-->`, `belong/switches.py`). The tests and `python3 -m belong run` exercise text
messages and the ID check with it on, and `tests/test_verify_off.py` the default (TRUST.md #122).

**The message channel** (`belong/channel.py`) is off unless the server's environment has `BELONG_CHANNEL=on` (exactly
"on", the same way). Off is the default: its routes (`/api/channel`, `/api/channel/...`, `/demo/channel` and the
phone actions `channel_address`, `channel_confirm`, `channel_settings`) answer 404, no page, phone, AI tool, website or
trust page offers it or shows an address for it (marked parts: `<!--#channel-->`, `<!--#nochannel-->`), and nothing is
sent or read. It is never on for real accounts. An account's email address is still what it signs in with. The tests
exercise the channel with it on, and `tests/test_channel_off.py` the default (TRUST.md #136).

**The Matchmaker AI in the demo** is on when `OPENAI_API_KEY` is set (the presenter panel says
"Matchmaker AI: OpenAI ... (synthetic and test profiles only)", or
"Matchmaker: rules"). `BELONG_MATCHMAKER=rules` turns it off, `BELONG_MATCHMAKER=ai` on. Its settings:
`OPENAI_MATCHMAKER_MODEL` (else `OPENAI_MODEL`; else pair verdicts and the check of one listing alone both on
gpt-6.1-terra, `belong/models.py`); `BELONG_MATCHMAKER_URL` to use another
server that speaks the Chat Completions format (a self-hosted open-weights model behind vLLM, llama.cpp
or Ollama; https, or http on this machine only, and no redirect is followed) with `BELONG_MATCHMAKER_KEY`
if it needs one (the OpenAI key only ever goes to OpenAI); `BELONG_MATCHMAKER_TIMEOUT` (seconds, default
120). Only the phones'
listings are matched in the demo, so only their pairs reach it. **Cost:** one request per phone listing
with up to 40 candidates, plus one small request asking about each phone listing alone (once for each version
of it), at most 80 pairs a run (the rest decided by the rules), each verdict kept until a listing of its request
changes; the presenter panel shows the tokens used. If it fails, or the Warden's check stops a request, the rules
decide.

**The batch run stays on the rules**, network-free, as in CI. `python3 -m belong run --matcher ai
[--ai-pairs 80]` runs the week with the Matchmaker AI (live: it costs money); `--matcher hostile` runs it
with a stand-in that says yes to every pair and answers out of shape (no model, no network, writes
nothing), to show the leak reports still pass. `python3 tools/compare_judges.py [--n 300] [--seed 7]`
compares the rules with the Matchmaker AI on the same shortlists and on pairs outside them, by
disagreement bucket, with the simulation's ground truth saying who is right, and the tokens used; it
sends nothing without `--yes` (live, it costs money).

**Stripe: the real ID check and payments, in Stripe's sandbox only.** Put `STRIPE_SECRET_KEY` (`sk_test_...`) and
`STRIPE_PUBLISHABLE_KEY` (`pk_test_...`) in `.env` and restart `python3 -m belong serve`: "Get verified" then goes to
Stripe Identity (a document and a matching live selfie, on Stripe's own page) and the $3 fee and the $9 Monthly plan to
Stripe Checkout (the amounts from the admin panel's numbers). The server checks the key's shape and asks Stripe whether
it is in live mode before it listens; a live key (anything but `sk_test_`/`pk_test_`), or a live answer, stops it with
exit code 78, and it says `Stripe: sandbox, webhooks on` or `off`. It never prints a key. In the sandbox no real card
is charged: pay with the test card `4242 4242 4242 4242` (any future date, any CVC), and use Stripe's test documents on
the ID page. Webhooks need `STRIPE_WEBHOOK_SECRET`; locally, run `stripe listen --forward-to
localhost:8000/api/stripe/webhook` and copy the `whsec_...` it prints. Without it the return page's own check does
what a person's flow needs, but a cancellation in Stripe's dashboard or a failed renewal isn't seen until they come
back. The hosted demo needs its public address added as a webhook endpoint in Stripe's dashboard
(`https://<host>/api/stripe/webhook`) with these events by name: `checkout.session.completed`,
`checkout.session.expired`, `customer.subscription.updated`, `customer.subscription.deleted`,
`invoice.payment_failed`, `identity.verification_session.verified`, `identity.verification_session.requires_input`,
`identity.verification_session.canceled`, `identity.verification_session.redacted`. One identity document verifies one
account, and a deleted account's document stays held for 30 days: if every sandbox check returns the same test
document, a second test account is refused ("That identity document already verified another account."). That is the
rule working: use another of Stripe's test documents, or a fresh test database. Payments need kept accounts, and
only the person's own phone starts one: a connected AI's tools offer no plan change or ID check. Without Stripe keys
everything below stays simulated.

**What is simulated.** Without Stripe keys: the ID check (no document is read) and payments ($3 to get verified, $9 a
month: nothing is charged). Always: text messages (no message is sent: the phone shows the code, labeled "Demo only:
no text message is sent") and, when it is on, the message channel (nothing is sent). Connecting your own AI is real OAuth (below). The compute puzzle, the one-account-per-number and
per-document rules, the daily allowances and every limit are real code, kept in memory, so a restart
forgets them, except what the accounts' database holds (one account per number and document). The server keeps
the admin panel's numbers (`out/admin.json`) and the accounts ("Run it online", Accounts); listings, matches and
messages start again on a restart.

## Run it online

Either way the demo password (`BELONG_PASSWORD`) is asked for on a sign-in page before anything else, and the
hosted demo won't start without one. It stays one shared demo session (TRUST.md §5, limit 17).

### On a VM (Debian 12 or Ubuntu 24.04, e.g. Google Compute Engine)

The demo keeps listening only on the VM itself; [Caddy](deploy/Caddyfile) is the way in, over HTTPS
with an automatic certificate, and [systemd](deploy/belong.service) keeps it running.

1. Let web traffic reach the VM: on Google Cloud, edit the VM and tick *Allow HTTP traffic* and
   *Allow HTTPS traffic*. (Reserving its external IP as static keeps the address from changing.)
2. Copy the code over without `.env` or history: `git archive --format=tar.gz -o belong.tar.gz HEAD`,
   then upload it (the browser SSH window has *Upload file*) and `mkdir belong && tar -xzf belong.tar.gz -C belong && cd belong`.
3. `sudo sh deploy/setup.sh ADDRESS`, where ADDRESS is a domain pointing at the VM, or, without one,
   its external IP with dashes plus `.sslip.io` (e.g. `34-1-2-3.sslip.io`).
4. `sudo nano /opt/belong/.env`: put in `OPENAI_API_KEY=...` and `BELONG_PASSWORD=...`, then
   `sudo systemctl restart belong`. Open `https://ADDRESS`.

`sudo journalctl -u belong` shows the server's own output (startup and errors, never requests).

**Passkeys** check their signatures with one package, installed once on the VM:
`sudo apt install python3-cryptography` (setup.sh installs it too). Without it the demo still runs and says passkeys
aren't available. Passkeys only work over https at the site's own name (or at `http://localhost:8000` on your own
computer), never at an IP address, and a passkey made at one address can't sign in at another: changing the site's
address loses every passkey.

**Accounts.** The online server is the only real account system. Accounts (not listings, which still start again on
every restart) live in `/var/lib/belong/belong.db`, a folder only the service's user can open, outside anything a
deploy replaces. Their key, where the database is and the site's name are in `/etc/belong/env` (root only:
`BELONG_ACCOUNT_KEY`, `BELONG_DB`, `BELONG_HOSTS`), which setup.sh makes once and never overwrites. The server says at
start which database it opened (`sudo journalctl -u belong`). If it stops with exit code 78, the key is missing or
doesn't match the database: put the old key back, or delete both the database and `/etc/belong/env` and run setup.sh
again to start with no accounts. Backups or disk snapshots of the VM hold copies of the database.

**Before merging the change that brings accounts**, on the VM (an update alone doesn't install the service file or
the folders): upload the new code and run `sudo sh deploy/setup.sh ADDRESS` again (step 3). It installs
`python3-cryptography`, makes `/var/lib/belong` and `/etc/belong/env`, and installs the new service file. If the merge
goes first, the server refuses to start rather than lose anything.

A local server (`python3 -m belong serve`) keeps its own throwaway database, `out/belong.db` with its key in
`out/account.key`: test accounts only, never shared with the online server (no database credentials on a laptop, and
a localhost passkey can't sign in online anyway). Delete both files to start fresh. Phone windows sign in per browser:
open them from the presenter's own browser, or sign in on another device with a passkey.
**Test people (pre-alpha).** Every server, the live one included, adds 5,000 simulated people in San Francisco at
every start (`belong/test_people_sf.json.gz`, built by `python3 tools/make_test_people.py` from
`tools/test_people_seeds.json`). Each has a color for a last name ("Sam Fuchsia") so they're easy to tell apart, and they
answer matches and messages by themselves (TRUST.md #162). `BELONG_TEST_PEOPLE=<file>` uses another file (a local
`out/test_people.json`, say), and `BELONG_TEST_PEOPLE=off` turns them off. They're never kept in the accounts' database,
so to remove all of them, set `PRE_ALPHA_TEST_PEOPLE` in `belong/server.py` to `""` (or delete the file) and deploy.

**Updates deploy themselves.** Once set up, every merge to `main` is sent to the VM by GitHub
([ci.yml](.github/workflows/ci.yml)) straight away, and the demo restarts fresh. Its tests ran on the pull request:
the quick set (every test but those marked `full_only` in `tests/helpers.py`, in six shares side by side,
`tools/test_shard.py`) and the leak runs; the full suite runs on demand (Actions > Tests and deploy > Run workflow), always
before a public launch, and nightly when `main` has changed since the last nightly run. One-time setup:
a deploy key (its private half is a GitHub secret, `VM_SSH_KEY`), the VM's address and host key as
repo variables (`VM_HOST`, `VM_KNOWN_HOSTS`), and on the VM `sudo sh deploy/allow-deploys.sh "<public
key>"`. That key can only run [belong-update](deploy/belong-update), which replaces the app's code and
restarts it; it never runs anything from the upload as root and never touches `.env`. Without the
setup, upload a new archive and run step 3 again (`.env` is kept).

When GitHub Actions can't run (its free minutes used up for the month), merge as usual and send `main` from your
own computer with `sh tools/deploy.sh` (the same upload, with the deploy key at `~/.ssh/belong_deploy`). It sends
`main` as it is on GitHub, never the folder's own changes, so run the tests yourself before merging.

### The account site (app.belong.one) and the demo

One server, two parts that share nothing (TRUST.md #127, #128). **The account site** is the product: `/` is the web app
once signed in (`web/app.html`, its own `app.js` and `app.css`; its data from `GET /me/phone`, its actions through
`POST /me/do/<action>`, exactly what a person's own phone can do: TRUST.md #134), `/account` a redirect to the website's account page (`site/account.html`), `/auth/...`
the sign-in routes the website's Sign in page (belong.one/signin.html) calls, `/staff` Belong staff's page, and
`/oauth/...` and `/mcp` a person's own AI. The web app's tour plays fixed files from `belong/web/tour/` (`tour.json`,
`tour.js`, and the narration in `voice/*.mp3`, generated once from `voice/script.json`), listed one by one in
`server.TOUR_FILES`. It holds real accounts only, matched by the rules alone; each person's own agent is OpenAI's model
when `OPENAI_API_KEY` is set (else the rules; never Claude: TRUST.md #132); it runs on real time (#131) and needs no demo
password. **The demo** (two phones, inspector, trust page, and the channel's inboxes when it is on) lives under
`/demo` with its synthetic people, behind `BELONG_PASSWORD`; its old paths (`/welcome`, `/trust`, ...) redirect there.
The connector demo is off.

**On this computer:** `python3 -m belong serve` (the web app at http://localhost:8000/ once signed in, the account page at
http://localhost:8100/account.html on the website, the demo at
http://localhost:8000/demo), and for the sign-in and account pages `python3 tools/build_site.py --app http://localhost:8000`
then `python3 -m http.server 8100 -d out/site` (http://localhost:8100/signin.html; the app answers that origin by default).
Locally both parts share one name; on the VM they don't. The web app opens on one chat with the person's agent, full screen; the menu's Dashboard item opens the dashboard (wide windows get the desktop one, narrower than 1024 px the phone's layout, and its rail's last button switches light and dark) and its Chat item goes back. Settings' Tour row starts the tour of the dashboard (it runs in the browser and sends nothing, plays on the dashboard alone and pauses on a narrower window; nothing offers it by itself, and `localStorage["belong.tour"]` remembers that it was seen).

**Before merging this change**, on the VM, in this order:
1. DNS: an `A` record for `app.belong.one` pointing at the VM's static IP. (`belong.one` itself stays on GitHub Pages.)
2. `/etc/caddy/Caddyfile`, first line: `app.belong.one, demo.34-66-86-34.sslip.io, 34-66-86-34.sslip.io {` (drop
   `belong.one`, which no longer points at the VM), then `sudo systemctl reload caddy`. sslip.io answers any name under
   the IP, so the demo's own name needs no DNS.
3. `/etc/belong/env` (root only): `BELONG_HOSTS=app.belong.one,34-66-86-34.sslip.io,demo.34-66-86-34.sslip.io` (the
   first name is the one the account page shows for adding Belong to an AI), `BELONG_DEMO_HOSTS=demo.34-66-86-34.sslip.io`
   (the demo answers only there; with none set the hosted server has no demo), and for Continue with Google
   `GOOGLE_CLIENT_ID=...` and `GOOGLE_CLIENT_SECRET=...`. `BELONG_SITE_ORIGIN` defaults to `https://belong.one` and
   `BELONG_RP_ID` (passkeys) to `belong.one`. Then `sudo systemctl restart belong`; it prints whether Google is on and how
   many accounts have no password and no Google (a count only).
4. Belong staff: `sudo sh -c 'set -a; . /etc/belong/env; cd /opt/belong && exec runuser -u belong -- python3 -m belong
   staff add USERNAME'` (as the database's own user, never root; `list` and `remove` the same way). That is the only way
   anyone becomes staff; `BELONG_ADMIN_PASSWORD` is ignored.

**Google Cloud console** (APIs and Services): an OAuth consent screen (External; scopes `openid` and `email` only), then
Credentials, Create credentials, OAuth client ID, Web application, with the authorized redirect URIs
`https://app.belong.one/auth/google/callback` and `http://localhost:8000/auth/google/callback`. Copy the client ID and
secret into `/etc/belong/env` (and `.env` locally). While the consent screen is in Testing, only the test users listed
there can sign in.

**What moving costs existing trial accounts:** passkeys made at the sslip.io name don't work at app.belong.one (they
now belong to belong.one); an old phone session on the sslip.io name comes over to the account site once if that name
stays a product name (as above); accounts with no password are asked to add one on the account page. Connected AIs
must be added again at `https://app.belong.one/mcp`. There is no password reset by email.

### Use Belong from your own AI

Belong's MCP server runs on the account site at `https://NAME/mcp` (NAME is the first name in `BELONG_HOSTS`:
`app.belong.one`), open to anyone: no demo password on `/mcp`, the discovery documents (`/.well-known/...`),
`/oauth/*` and `/puzzle`. Every person signs in on Belong's own page, the same ways as on the website (email and
password, Continue with Google, a passkey, or this browser's session), or makes a new account there. Listings still reset when the server restarts; an
account and its connected AIs stay.

- **On this computer.** `python3 -m belong serve`, then `python3 tools/mcp_try.py`: it registers, opens Belong's page
  in your browser, catches the code on 127.0.0.1, swaps it for tokens, lists the tools, reads your account and starts a
  listing (solving the compute puzzle itself). Or the MCP Inspector:
  `BELONG_MCP_ORIGINS=http://localhost:6274 python3 -m belong serve` (cross-origin headers for that origin only;
  never on the VM), `npx @modelcontextprotocol/inspector`, transport Streamable HTTP, URL
  `http://localhost:8000/mcp`, its OAuth flow, and a made-up number like +44 7700 900123 (the code shows on screen).
  The Inspector draws MCP Apps cards, so a match card can be looked at there.
- **Claude** (web, Desktop and mobile; custom connectors need a plan that has them): Settings, Connectors, *Add custom
  connector*, URL `https://NAME/mcp`, advanced settings left empty, then Connect: Belong's page opens; sign in or up
  and press Connect. Turn Belong on in a chat from its tools menu. **Claude Code:**
  `claude mcp add --transport http belong https://NAME/mcp`, then `/mcp` to sign in. Claude Code runs on your own
  computer, so Belong never treats it as a known AI: it solves a compute puzzle for each new listing.
- **ChatGPT:** with developer mode on (Settings, Apps and Connectors, Advanced), create a connector with the URL
  `https://NAME/mcp` and OAuth as its authentication. OpenAI's own help pages describe the current menus.
- **Gemini, Grok and others:** any client that supports remote MCP servers with OAuth can add `https://NAME/mcp` the same
  way; each is an AI Belong doesn't know and solves a compute puzzle for each new listing (untested).
- **Match cards.** Where the AI app supports MCP Apps (Claude and ChatGPT say they do), a match shows as Belong's card
  with what the other person shows and Yes and No, checking for changes while it is on screen; elsewhere the same reply
  arrives as text. The Belong app always updates too.
- **Disconnect** from Belong itself: the account page, Connected AIs.

**Which AIs are known.** A known AI (Belong's list in `belong/clients.py`, from each company's own documents) skips
only the compute puzzle for a new listing. A connection is known in one of two ways: its company signs each token
request (no company publishes the keys for that yet), or its sign-in returns to that AI's own address and every token
request comes from inside the company's own published egress ranges (Anthropic's outbound addresses for Claude,
OpenAI's `chatgpt-connectors.json` for ChatGPT; the sources and the day they were read are in `clients.py`). A renewal
from outside the ranges makes a connection unknown for good. Claude Code, Gemini, Grok and every other AI solve the
puzzle. Belong reads the caller's address from the connection, or from `X-Forwarded-For` only behind its own proxy
(`BELONG_BEHIND_PROXY=1`, as on the VM), and the ranges change: refresh them in `clients.py` from those sources from
time to time.

### Moving from sslip.io to belong.one

1. DNS at the registrar: an `A` record for `belong.one` (and `www` if wanted) pointing at the VM's static external IP,
   and an `AAAA` record only if the VM has IPv6.
2. Caddy gets a certificate for every name on its address line by itself once DNS points at the VM: in
   `/etc/caddy/Caddyfile`, change the first line to `belong.one, 34-66-86-34.sslip.io {` (both names while people
   move), then `sudo systemctl reload caddy`.
3. In `/etc/belong/env` (root only; setup.sh never overwrites it) set `BELONG_HOSTS=belong.one,34-66-86-34.sslip.io`:
   the first name is the one Settings shows for adding Belong to an AI, and each listed name answers as its own
   issuer. Then `sudo systemctl restart belong`. Later, drop the old name from both files.

What a move costs: accounts stay (they are on the VM, not tied to a name). A passkey made at one name never works at
another, so people add a new one after signing in another way. Connected AIs must be added again at the new address:
the OAuth issuer and the token audience are the name, so tokens from the old one don't work at the new one (a
connection made at the old name keeps working there while it is listed).

### Or on Google Cloud Run

The [Dockerfile](Dockerfile) runs the same server in a container. Google builds it from this
folder (`.gcloudignore` keeps `.env` and `.git` out), and the OpenAI key and a demo password come
from Secret Manager at run time. Everyone has to share the one demo, so it runs as one instance.

```bash
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com secretmanager.googleapis.com
# The key from your .env, and a password you choose (typed, not shown, not saved in history):
grep '^OPENAI_API_KEY=' .env | cut -d= -f2- | tr -d '\r\n "' | gcloud secrets create openai-api-key --data-file=-
read -s "PW?Demo password: " && printf %s "$PW" | gcloud secrets create belong-password --data-file=- && unset PW
# The account key the server needs to start (64 hex characters, made here, never shown or saved):
python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | gcloud secrets create belong-account-key --data-file=-
# Let Cloud Run read them:
SA="$(gcloud projects describe "$(gcloud config get-value project)" --format='value(projectNumber)')-compute@developer.gserviceaccount.com"
for s in openai-api-key belong-password belong-account-key; do gcloud secrets add-iam-policy-binding $s --member="serviceAccount:$SA" --role=roles/secretmanager.secretAccessor; done
# Build and deploy (run again to update; each deploy starts the demo fresh). The first deploy prints the service's
# address; put its name (without https://) in BELONG_HOSTS and deploy again, or every page answers 421:
HOST=belong-XXXXXXXXXX-uc.a.run.app
gcloud run deploy belong --source . --region us-central1 --allow-unauthenticated \
  --min-instances 1 --max-instances 1 \
  --set-secrets OPENAI_API_KEY=openai-api-key:latest,BELONG_PASSWORD=belong-password:latest,BELONG_ACCOUNT_KEY=belong-account-key:latest \
  --set-env-vars BELONG_HOSTS=$HOST
```

`--allow-unauthenticated` lets the page load at all; the demo password is what keeps people out.
`--max-instances 1` keeps everyone on the same demo; `--min-instances 1` keeps it from being reset
when idle, at the cost of one instance kept warm. To take it down:
`gcloud run services delete belong --region us-central1`.

Cloud Run isn't a setup for accounts: an instance has no disk of its own, so accounts go with it, and the image has
no `cryptography`, so there are no passkeys (TRUST.md §5, limit 35). The server still needs `BELONG_ACCOUNT_KEY`
and `BELONG_HOSTS` (both in the commands above): without the key it stops at start (exit 78), and without the host
every page answers 421.

## The website

`site/` is the public website, five pages by choice: the landing page (`index.html`, short and visual, for anyone),
the Use page (`use.html`): the ways to use Belong first, then everything an AI agent needs to connect, the developer
page (`developers.html`), for connecting an app, and Sign in (`signin.html`, which calls the account site; signing in comes back to the landing page, whose menu then offers the account page (`account.html`, on the website), the web app and, for staff, Admin). The
technical parts of the Use and developer pages are Markdown, `site/use.md` and `site/developers.md`, made into their
pages through `site/_page.html` and `site/_developers.html`; the Markdown itself is published beside them, with
`site/llms.txt` pointing to it, so agents can read it as plain text. It is plain
HTML on the Belong design system, with its logo files; what runs on the visitor's side is only its own small
scripts (the password gate, in-page scrolling, the hero scene's pause button, the badges, and the Sign in and account
forms). `python3 tools/build_site.py` builds it into `out/site` with the design system's files, fonts and logo
copied in, so it loads nothing from any other host. It never links to the demo, which is internal, or to the source
repository. Locally, `python3 -m http.server 8100 -d out/site` (or the `site` preview in `.claude/launch.json`).

**It deploys itself.** Every merge to `main` (tested on its pull request) is built and pushed, as plain files, to the
public repo `belong-one/website`, whose GitHub Pages serves it at https://belong.one
([ci.yml](.github/workflows/ci.yml), the `site` job); this repo stays private. `site/CNAME` carries the domain.
The published commit is made as kktsuper, under GitHub's no-reply address. One-time setup, in this repo's
Settings > Secrets and variables > Actions: the secret `WEBSITE_DEPLOY_KEY`, the private half of an SSH key pair
whose public half is a deploy key with write access on `belong-one/website`. Until it is set the job publishes
nothing. On `belong-one/website`, Settings > Pages publishes the `main` branch with the domain belong.one.
When GitHub Actions can't run, `sh tools/publish_site.sh` does the same from your own computer, from `main` as it
is on GitHub, signed in with `gh`.

`tests/test_site.py` holds the built pages and the plain text to the same rules as the app's pages: the name without
its stop and the design system's logo, "shown" and "hidden" only, colors from the tokens alone, motion only without
reduced motion, never overclaiming privacy, none of the demo's examples,
no link to the demo or the repository, every local link working, and nothing loaded from elsewhere. It checks there
are exactly the five pages and the three plain texts.

## Layout

```text
belong/                                    [open] = published as open source
  schema.py        [open] data model: built-in fields, open-detail     SPEC §4
                          rules, the one normalizer, comparisons,
                          sensitive words, follow-up menu
  warden.py        [open] entry + exit checks, sealed outputs, the     §7
                          shared list, hash-chained receipts
  leaks.py         [open] independent leak audit (and of what the      §8.6
                          Matchmaker AI is sent)
  attest.py        [open] measurements, simulated attestation, the
                          list of published files
  places.py        [open] the world city list: resolve a city, how     §5
                          far apart two are (reads places.tsv)
  places.tsv       [open data] the world city list itself, built by
                          tools/make_gazetteer.py from GeoNames
  matching/        private matching: no network, files or logging
    __init__.py    [open] isolation rules for matching code
    contract.py    [open] the only shapes the Matchmaker may hand the Warden
    marketboard.py [open] stores listings
    matcher.py     [open] OfflineMatcher (rules)                        §5, §8.3
    hybrid.py      [open] LLMMatcher: the rules narrow, an injected     §3, §8.3
                          judge judges the fuzzy part (no network here)
    intent.py      [open] reads free-text intents into structure
    narrow.py      [open] how, where (travel), what (word index)       §8.2
                          -> shortlists
    text.py        [open] small TF-IDF embedding
  agent.py         personal agent: drafts listings, relays answers     §3
                   (rule-based fallback)
  agent_llm.py     personal agent powered by Claude, plus the instructions
                   and draft checks shared by every model-powered agent
  agent_openai.py  personal agent powered by OpenAI (standard library only)
  matchmaker_openai.py [open] the Matchmaker AI's judge over a Chat     §3, §8.3
                   Completions API (OpenAI's by default; standard library only)
  synth.py         synthetic people (regional names) + ground truth §8.1
  evaluate.py      match quality vs ground truth; narrowing's word index
                   vs the catch-all group it replaced
  sim.py           one simulated week, end to end                      §8.5
  demo.py          two-person demo session + boundary log, and phones for
                   synthetic people taken over from the inspector
  probe.py         canary test + attack suite for outside agents, and stand-in
                   Matchmaker AIs that answer as badly as they can
  doors.py         [open] the door in (text message), the compute       §2
                          puzzle, and the ID check (simulated)
  clients.py       [open] the known AIs, from their companies' own docs  §2
  oauth.py         [open] Belong as the authorization server for a      §2
                          person's own AI (codes, tokens, renewal)
  jws.py           [open] a known AI's signed client assertion (RS256)   §2
  cimd.py          [open] the one outbound fetch: an AI's client document §2
  mcp.py           [open] the MCP endpoint: both eras, the bearer token,  §6.4
                          and the account a call acts for
  connected.py     the tools a person's own AI calls: the phone's own      §6.4
                          actions, replies from the phone's own view
  connector_demo.py  /connector's played AI: a message as one tool call    §6.4
  accounts.py      [open] kept accounts (SQLite), signed-in browsers,     §2
                          passkey challenges, which phone a browser holds
  passkeys.py      [open] passkeys checked strictly (WebAuthn: CBOR,      §2
                          keys, signatures through cryptography)
  plans.py         the numbers behind plans and doors, their ranges and fixed words  §2
  usage.py         counting the tokens a person's agents use, for their plan   §2
  server.py        web server (loopback only unless hosted; optional password)
  web/             demo.html, trust.html, index.html (inspector), channel.html (the channel's inboxes),
                   admin.html (admin panel), authorize.html (sign-in for your own AI), puzzle.html
                   (a new listing's compute puzzle, in the person's browser), match-card.html (the match
                   card inside a person's AI, MCP Apps), connector.html and connector-callback.html (the
                   /connector demo), nav.js (menu)
    ds/            the Belong design system: tokens.css (generated by
                   tools/make_tokens_css.py), belong.css (components), fonts
tests/             privacy, entry, isolation, matching (and its order), demo, trust
tools/             compare_narrowing.py, compare_judges.py (rules vs the Matchmaker AI;
                   live, opt-in), make_tokens_css.py, make_gazetteer.py (the world city list)
```

## Credits

The world city list (`belong/places.tsv`) is built from [GeoNames](https://www.geonames.org) data
(cities15000 and countryInfo), licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
