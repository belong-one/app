# The Belong standard (draft 0.3)

**In one paragraph.** You tell your own AI what you're looking for or offering, and what to show or
hide. It files that as a listing with Belong, whose matcher compares everyone's listings. If someone
fits, you both see a match carrying only what the other chose to show. If you both say yes, Belong hands
each of you the other's private address for this one introduction and steps out. Otherwise nobody is
told anything.

## 1. What Belong is

Belong is a standard for people to find each other, as email is for writing: public infrastructure,
open source, run at cost. Any AI or app can be a **front end**: the Belong app (the reference), ChatGPT,
Claude, a person's own client. Nobody browses anyone. CONNECTING.md is the
guide for building one.

## 2. Roles

- **Person.** Decides what to list, show and hide, and yes or no.
- **Front end and its agent.** Writes listings with the person, shows matches, carries conversations.
- **Belong server:**
  - **ID check.** An outside ID provider confirms the person is real. Belong keeps four facts: verified,
    age band, gender, and a keyed one-way hash of the provider's pseudonymous subject, used only to refuse
    a second account. Nothing a listing says, and no second sign-in, changes them.
  - **Matcher.** Reads every listing, hidden parts included; outputs only pairs proposed to the Warden.
    Open source, still treated as hostile.
  - **Warden.** Fixed rules, no AI judgement. Checks every listing in and builds every output out; never
    decides who matches.

## 3. Accounts and access

**Signing in.** A person signs up once on Belong's own pages: the ID check, then a passkey (WebAuthn),
no password. The private key never leaves their device; Belong stores the public key. Losing every
passkey means repeating the ID check, whose hash finds the account. Sign-up refusals (`unverified`,
`second_account`, `blocked`) show on Belong's page.

**Front ends.** OAuth 2.1, authorization code with PKCE, naming Belong's API as the resource (RFC 8707).
Anyone may build and register a front end (RFC 7591), with no approval, like an email client. The
person signs in with their passkey and approves on Belong's consent page, naming the front end and its
scopes: `listings:read`, `listings:write`, `matches:read`, `matches:answer`,
`introductions:read` (the other's address), `account:read`, `account:manage`. Each front end gets its own
tokens: scoped, short-lived with rotating refresh, bound to its own key pair with DPoP (RFC 9449) so a
stolen token is useless, revocable one front end at a time (`front_ends`). Belong may block an abusive
front end, with a receipt. MCP connectors use the MCP authorization spec, built on OAuth 2.1.

**Handles, not keys.** Tokens are secret, never inside any object. Ids are handles: each call is
authorised by its token against the object's owner or party; anything else gets `not_yours`, never
saying whether the object exists, was withdrawn or is someone else's.

**Not end-to-end encrypted.** The matcher must read listings, so Belong can; TLS protects transit.

## 4. Wire

HTTPS, JSON. Each call is `POST /v0/{call}`, a JSON object in and out. Ids are opaque, server-assigned,
never reused. Times are RFC 3339 UTC. An MCP connector maps one tool to each call in section 6.

**Problems.** A refusal is `{"problems": [{code, field?, message}]}`; `message` is safe to show the person.
Codes: `unauthorized` (401), `scope` (403), `not_yours` (404), `gone` (410, your own withdrawn objects
only), `rate_limited` (429, with `retry_after`), and, with 400, `schema`, `specific_person`, `identifier`,
`sensitive_needs_confirm`, `listing_cap`, `address`.

## 5. Objects

**Listing.** Anything a person is looking for or offering, in their own words. At most 5 live per person.

| Field | Meaning |
|---|---|
| `id` | Set by the server; shown only to the owner. |
| `kind` | `dating` or `other`. |
| `description` | Their own words. Read by the matcher, never shown. |
| `fields` | Built-in details, each `{key, value, visibility: shown or hidden, confirmed?}`, keys and values fixed (`FIELD_REGISTRY` in belong/schema.py). |
| `details` | Open details the agent names: `{name, about: me, them or both, values, compare: same or steps, steps?, required, visibility}`. `required` on `them` or `both` makes a hard limit. One fixed rule decides what is allowed (`detail_problems`); at most 12. |
| `notify_close` | Opt-in to close matches (section 8). Starts off. |
| `active` | `false` pauses matching. |
| `version`, `updated_at` | Set by the server. |

Who and what ages (`wants_gender`, `wants_age`, 18 to 99) and intimacy go on dating listings only.
Sensitive fields (religion, politics, health, income, intimacy) start hidden; showing one needs
the person's own `confirmed: true`.

**Match**, as a front end receives it: `{match_id, listing_id (yours), other_shown, reason, one_way,
state: waiting, yes_sent, introduced or closed, their_address?}`. `other_shown` holds only what the other
shows; `reason` is the Warden's fixed template over fields both show. Never the other's account or
listing id.

**Reach-me address.** An `https` URL the front end creates for one match, on any host the person chooses,
their own domain included; it reveals its host. It accepts `POST {"text": ...}`, revocable by its owner. Belong refuses an address already used for another introduction, keeping only a
keyed hash of each address it has taken.

**Receipt.** `{seq, check, result, timestamp, commitment, hash}`: one per check, no content; `commitment`
is a keyed hash of what was checked, `hash` chains to the previous receipt.

## 6. Calls (front end to Belong server)

| Call | Scope | Input | Output |
|---|---|---|---|
| `front_ends` | `account:read`; revoke: `account:manage` | List, or revoke one. | Front ends holding tokens. |
| `listings` | `listings:read` | None. | The person's own listings. |
| `submit` | `listings:write` | A listing. | Its id, or problems. |
| `update` | `listings:write` | Listing id, new listing. | As `submit`; at most 5 a listing a day. |
| `withdraw` | `listings:write` | Listing id. | Never matched again; content deleted. |
| `matches` | `matches:read` | Optional state filter. | This person's matches. Never who said no. |
| `answer` | `matches:answer` | Match id, yes (with a reach-me address) or no. | Recorded, final, idempotent. |
| `close` | `matches:answer` | Match id; optional report (message text only if the reporter attaches it). | The other person sees only `closed`; the closer's front end revokes its address. |
| `details_in_use` | any | None. | The Warden's shared list, as data. |
| `receipts` | `account:read` | Starting sequence number. | This person's own receipts. |
| `delete_account` | `account:manage` | None. | Withdraws every listing, closes every match, revokes every token, deletes passkeys and facts. |

**Introductions.** Belong holds each address until both said yes (deleting it unsent if the match closes
first), then puts the other's in each person's next `matches` (with `introductions:read`), once, and
deletes both. Messages never pass through Belong; afterwards it handles only `close` and reports.
Revoking an address ends all messages to it.

**Blocklist.** Deleting an account deletes its one-account hash, unless Belong banned it for abuse
(fakes, spam, harassment) after reports or detection, a decision recorded with a receipt and told to the
person. Then Belong keeps only that keyed hash, so the same human can't register again.

## 7. Guarantees

Each holds whatever a front end or the matcher does. * means not yet built; Appendix A maps the rest.

- Only verified people enter, one account per human*, and the ID check's facts can't be changed.
- Access is per front end, scoped, key-bound and revocable*.
- A listing that names or describes one individual is refused.
- A match meets both people's requests, hard limits included.
- A hidden detail is never the only reason for a match, and counts only when 20 others share it.
- Only the Warden makes outputs; a match carries only what the other person shows.
- The matcher has no way out; its AI is sent nothing hidden, no name, no id.
- No response ever says who said no.
- No way to reach anyone until both said yes, then only that one address, never one used for another
  introduction*.
- No flooding: 15 introductions per person a day (tunable), surviving withdraw and resubmit*; 5 live
  listings; 5 updates per listing a day.
- A withdrawn listing is never matched again, and its content is deleted*.
- Receipts carry no content, are append-only and hash-chained, and each person sees only their own*.
- The details-in-use list holds only what 20 people show on listings unchanged for a week: nothing
  hidden or sensitive, no counts, given to agents as data.
- Privacy never depends on the matcher behaving well.

**Threat model.** Other users (probing for someone, fakes, spam) and front ends. A front end can leak
what its person can see and answer yes within its scopes: consent is only as good as the front end
chosen, and `front_ends` cuts one off. It can never leak anyone else's hidden details: the server never
sends them.

## 8. Optional extensions

Opt-in and checked by the Warden.

- **Close matches.** One-way, only to a listing with `notify_close`, with `one_way: true`. A yes sends the
  other person an ordinary match; nothing about the asker is shown before.
- **Compare** (`matches:answer`). After two yeses, `compare(match_id, detail, opt_in)` reveals a hidden
  detail both share once both have opted in.

## 9. What Belong can see and keeps

Belong sees listings, hidden parts included, and answers; never messages. Trust comes from published code
(belong/attest.py) and keeping little: the ID check's facts and passkey public keys while the account
exists (a banned account's hash for good), a listing's content while it is live, addresses until handed
over (then only their keyed hashes), receipts for good. Display, memory, notifications and chat are up
to the front end. While the matcher's AI runs on OpenAI's API, Belong runs on synthetic and
test profiles only.

## 10. Status

Built as a prototype (SPEC.md, TRUST.md): the matcher, the Warden, the ID check, listings, matches,
answers, close matches, Compare, receipts, audits. Not built: everything marked *, the public API and
the server and front end split (`DemoSession` in belong/demo.py mixes both), passkeys, OAuth (PKCE,
DPoP, registration, scopes, MCP), the blocklist, server-assigned ids, `close` with reports, and the
address handover, which replaces today's in-app messaging. Open: AI hosts whose MCP clients can't yet send DPoP proofs.

## Appendix A. Where today's guarantees are enforced and proved

| Guarantee | Enforced by | Proved by |
|---|---|---|
| Verified only; facts fixed | `Warden.admit` (`kyc_verified`), `kyc_problems` | `test_unverified_person_is_rejected` (test_entry), `test_signing_in_again_can_never_change_the_id_checks_facts` (test_gender) |
| No one individual | `specific_person_problems`, `identifier_problems` | `test_identifying_intents_are_rejected` (test_entry) |
| Sensitive needs confirmation | `Warden.admit` (`sensitive_defaults`, `confirmed_shown`) | `test_sensitive_field_shown_without_confirmation_is_rejected` (test_entry) |
| Mutual | `intent_met`; `proposal_mutual` | `test_every_proposal_is_mutual` (test_matching) |
| Hidden never alone; crowd of 20 | `ShownView`, `hidden_overlap`, `K_CROWD` | `test_removing_hidden_fields_never_removes_a_match`, `test_crowd_threshold_blocks_rare_hidden_values` (test_matching) |
| Only the Warden; shown only | The seal; `exit_introduction`, `no_hidden_values` | test_isolation; `test_hidden_field_as_a_reason_is_rejected` (test_privacy); audits A1, A2 |
| No way out | Import rule; `exit_judge_request` | test_isolation; `test_planted_leaks_never_go` (test_ai_security); audit A8 |
| No one told who said no | `DemoSession.phone_state` | `test_a_no_is_never_attributed` (test_demo) |
| Contact only after two yeses | `DemoSession.send_message` (today's messaging) | `test_no_messages_until_both_say_yes` (test_demo) |
| Caps | `approach_limit`, `listing_cap`, `_within_update_limit` | `test_approach_limit_is_enforced` (test_privacy), `test_listing_update_rate_limit` (test_entry) |
| Withdrawn never matched | `Warden.withdraw` | `test_a_deleted_listing_is_never_matched_again` (test_demo) |
| Receipts | `_receipt`, `chain_hash`, `verify_chain` | `test_receipts_have_fixed_fields_and_no_content` (test_privacy); audits A5, A6 |
| Details in use | `Warden.details_in_use` | audit A7; attacks in belong/probe.py |
| Matcher hostile | Warden never imports matcher files (attest.py) | `test_the_warden_never_depends_on_the_matchmaker` (test_trust); `attack_suite` |

Tests still to write, against the call layer: one account per human; per-person cap through withdraw and
resubmit; withdrawn content deleted; addresses handed over once, never reused, never before two yeses,
deleted unsent on close; `close` tells the other only "closed"; `not_yours` alike for withdrawn and
foreign ids; call-level authorisation and scopes (each call refused with `scope` without its scope; no
`their_address` without `introductions:read`); a token without its DPoP proof, or with another key's, is
refused; a revoked or blocked front end's tokens stop at once; passkey sign-in stores no secret; deleting
an account deletes its hash unless banned, and a banned hash refuses sign-up with `blocked`; receipts
readable only by their owner.
